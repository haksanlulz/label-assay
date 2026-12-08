"""FastAPI application — the imperative shell.

A single-label flow: upload a label image plus the application details, get a
verdict page. Server-rendered; no JavaScript is required — the whole flow works
with scripting disabled, and the one script on the upload forms is an
enhancement (static/submit-guard.js) that keeps a re-click during the check
from firing a duplicate paid call. Infrastructure failures render a clean
message, never a stack trace.
"""

from __future__ import annotations

import asyncio
import base64
import csv
import io
import logging
import os
import tempfile
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.types import ASGIApp, Receive, Scope, Send
from starlette.formparsers import MultiPartException
from starlette.datastructures import UploadFile as StarletteUploadFile

from label_assay import __version__
from label_assay.config import get_settings
from label_assay.domain.models import Application, LabelReport, Verdict
from label_assay.extract.base import Extraction
from label_assay.extract.images import preview_jpeg
from label_assay.rulebook.loader import load_rulebook
from label_assay.web import batch as batchmod
from label_assay.web.budget import DailyBudget
from label_assay.web.comparison import compare_reports, read_saved_report
from label_assay.web.review import router as review_router
from label_assay.web.service import ExtractionUnavailable, check_label, default_extractor, replay_pack

logger = logging.getLogger(__name__)

_BG_TASKS: set = set()  # keep references so fire-and-forget batch jobs aren't GC'd
# Bounds what this public instance can spend in a day. The provider-side workspace
# spend cap is the hard ceiling; this makes the app degrade politely first.
_BUDGET = DailyBudget(limit_usd=get_settings().daily_budget_usd)

_WEB = Path(__file__).parent
_TEMPLATES = Jinja2Templates(directory=str(_WEB / "templates"))
_TEMPLATES.env.globals["replay_mode"] = lambda: bool(get_settings().replay_dir)

_MAX_BYTES = 5 * 1024 * 1024
_MAGIC = (b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")

# The single-label form's rotation select: the value is the clockwise angle the
# label *appears* rotated by, as the person sees it; the service undoes it with
# the matching counter-clockwise transpose. Anything else is a hand-edited form.
_ROTATION_CHOICES = {"0": 0, "90": 90, "180": 180, "270": 270}

# First-person for the uncertain state (research: it reduces over-reliance), and
# TTB's own "needs correction" vocabulary for a failure rather than a red "error".
_VERDICT_COPY = {
    Verdict.PASS: ("Compliant", "This label passed every automated check below."),
    Verdict.NEEDS_REVIEW: (
        "Needs Your Review",
        "I couldn't verify everything automatically. Check the items marked for review below.",
    ),
    Verdict.FAIL: (
        "Needs Correction",
        "At least one finding below needs correction.",
    ),
}

# One owner for the plain-language per-finding vocabulary. The batch table's JS
# renders the same words from its own map (the two surfaces cannot share code
# across the wire); a test pins them equal.
_VERDICT_LABEL = {
    Verdict.PASS: "Compliant",
    Verdict.NEEDS_REVIEW: "Needs review",
    Verdict.FAIL: "Needs correction",
    Verdict.NOT_EVALUABLE: "Not checked",
}
_TEMPLATES.env.globals["verdict_label"] = _VERDICT_LABEL

# The reader's fields echoed back on the result page, in display order, using
# the form's own vocabulary. The government warning is rendered as presence
# only — its wording and format are already judged (and diffed) in the findings.
_READ_FIELDS = (
    ("brand_name", "Brand name"),
    ("class_type", "Class or type"),
    ("alcohol_content", "Alcohol content"),
    ("net_contents", "Net contents"),
)


_WARM_ON_STARTUP = True  # tests flip this off; a deployed process warms the reader


def _warm_reader() -> None:
    """One tiny generated image through the real extraction path, so the first
    user's check never pays the provider's connection + model cold start. Costs
    one budget reservation (~$0.005, EST_COST_PER_LABEL_USD) per process restart
    — accepted, because the first click after a deploy is the first impression.
    """
    settings = get_settings()
    if not settings.reader_key() or not settings.warm_reader:
        return  # nothing to warm, or a run that wants no call but its labels
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (64, 64), "white").save(buffer, format="PNG")
    try:
        check_label(
            buffer.getvalue(),
            Application(),
            extractor=default_extractor(settings),
            budget=_BUDGET,
            background=True,  # a user's first click still outranks the warm-up
        )
        logger.info("Reader warm-up complete")
    except ExtractionUnavailable as exc:
        # Budget exhausted or reader unavailable: the warm-up is an optimization,
        # so skip quietly rather than mark the boot degraded.
        logger.info("Reader warm-up skipped: %s", exc)
    except Exception:
        logger.warning("Reader warm-up failed; first request pays the cold start", exc_info=True)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    # Boot-time validation and warmup: a corrupt rulebook should fail the deploy
    # right here, not 500 on the first request, and the OCR engine's multi-second
    # init should be paid before traffic, not inside the first user's check.
    logging.basicConfig(level=logging.INFO)
    load_rulebook()
    from label_assay.extract.ocr import engine_options, set_engine_threads

    set_engine_threads(get_settings().ocr_threads)  # before the first read builds the engine
    logger.info("OCR engine options: %s", engine_options() or "engine default")
    await asyncio.to_thread(_ocr_status)
    # Replay mode loads its pack here, so a broken pack fails the boot, and
    # never warms the reader: the demo makes no reader call at all.
    if replay_pack(get_settings()) is not None:
        logger.info("Replay mode: %d sample labels", len(replay_pack(get_settings()).samples))
    elif _WARM_ON_STARTUP and get_settings().reader_key() and get_settings().warm_reader:
        # Fire-and-forget: startup never blocks on (or crashes from) a network
        # call — _warm_reader catches everything and only logs.
        task = asyncio.create_task(asyncio.to_thread(_warm_reader))
        _BG_TASKS.add(task)
        task.add_done_callback(_BG_TASKS.discard)
    yield


# The interactive docs are off. /check is unauthenticated and spends real money
# per call, so a "Try it out" button on a public deployment is a standing invitation
# to drain the daily budget. The budget guard bounds the cost; it is not an
# authorization mechanism and was never meant to be one. The README documents every
# route, so nothing is lost but the button.
app = FastAPI(
    title="LabelAssay",
    version=__version__,
    lifespan=_lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.mount("/static", StaticFiles(directory=str(_WEB / "static")), name="static")
app.include_router(review_router)


# Headroom over the largest legitimate request — the 1.6 GB batch total plus
# multipart framing — so any declared body past it is a mistake or an attack,
# refused before a byte of it streams.
_MAX_REQUEST_BYTES = 1_700_000_000
_MAX_OTHER_REQUEST_BYTES = 32 * 1024 * 1024
_BATCH_UPLOAD_SLOT = threading.BoundedSemaphore(1)
_OTHER_UPLOAD_SLOTS = threading.BoundedSemaphore(4)
_TOO_LARGE_BODY = (
    b"That request is larger than this server accepts in one upload. "
    b"Split the batch and try again."
)


_STALLED_BODY = b"The upload stopped arriving, so it was abandoned. Please try again."
# How long a request body may go quiet, and how long it may take in all. The
# second bound is what stops a body sent one byte at a time.
_BODY_IDLE_SECONDS = 30.0
_BODY_TOTAL_SECONDS = 120.0
_BATCH_BODY_TOTAL_SECONDS = 900.0


class _UploadStalled(MultiPartException):
    """The request body stopped arriving. A MultiPartException so that the
    multipart parser closes its partly written files, as it does for a
    disconnect."""


class _UploadLease:
    """Keep the batch admission slot until both request and job have finished."""

    def __init__(self, semaphore: threading.BoundedSemaphore) -> None:
        self.semaphore = semaphore
        self.references = 1

    def retain(self) -> None:
        self.references += 1

    def release(self) -> None:
        self.references -= 1
        if self.references == 0:
            self.semaphore.release()


class _RequestSizeCeiling:
    """Bound received bytes before multipart parsing, and limit concurrent spools."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self._app = app
        self._max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        is_batch = scope.get("method") == "POST" and scope.get("path") == "/batch"
        ceiling = self._max_bytes if is_batch else min(self._max_bytes, _MAX_OTHER_REQUEST_BYTES)
        if self._declared_length(scope) > ceiling:
            await send(
                {
                    "type": "http.response.start",
                    "status": 413,
                    "headers": [
                        (b"content-type", b"text/plain; charset=utf-8"),
                        (b"content-length", str(len(_TOO_LARGE_BODY)).encode("ascii")),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": _TOO_LARGE_BODY})
            return
        lease = None
        if scope.get("method") == "POST":
            slot = _BATCH_UPLOAD_SLOT if is_batch else _OTHER_UPLOAD_SLOTS
            if not slot.acquire(blocking=False):
                body = b"The server is busy processing uploads. Please try again shortly."
                await send({"type": "http.response.start", "status": 503,
                            "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                        (b"retry-after", b"5")]})
                await send({"type": "http.response.body", "body": body})
                return
            lease = _UploadLease(slot)
            scope["label_assay.upload_lease"] = lease

        received = 0
        exceeded = False
        stalled = False
        body_done = False
        response_started = False
        error_body_sent = False
        loop = asyncio.get_running_loop()
        give_up_at = loop.time() + (_BATCH_BODY_TOTAL_SECONDS if is_batch else _BODY_TOTAL_SECONDS)

        async def bounded_receive():
            nonlocal received, exceeded, stalled, body_done
            if body_done or lease is None:
                # After the body, a receive waits for the client to go away;
                # that wait is the server's to make, with no deadline.
                return await receive()
            # A body that stops arriving, or arrives a byte at a time, would
            # otherwise hold its upload slot for as long as the sender liked:
            # four such requests refused every real upload.
            patience = min(_BODY_IDLE_SECONDS, give_up_at - loop.time())
            try:
                message = await asyncio.wait_for(receive(), timeout=max(patience, 0.001))
            except asyncio.TimeoutError:
                stalled = True
                raise _UploadStalled("Upload stalled") from None
            if message["type"] == "http.request" and not message.get("more_body", False):
                body_done = True
            if message["type"] == "http.disconnect":
                # MultiPartParser closes its partial files on this exception;
                # its ordinary ClientDisconnect path does not do so explicitly.
                raise MultiPartException("Upload disconnected")
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > ceiling:
                    exceeded = True
                    # Starlette closes partially spooled multipart files for this
                    # exception; FastAPI turns it into a response below.
                    raise MultiPartException("Request body too large")
            return message

        async def bounded_send(message):
            nonlocal error_body_sent, response_started
            if exceeded or stalled:
                status, body = (413, _TOO_LARGE_BODY) if exceeded else (408, _STALLED_BODY)
                if message["type"] == "http.response.start":
                    response_started = True
                    await send({"type": "http.response.start", "status": status,
                                "headers": [(b"content-type", b"text/plain; charset=utf-8"),
                                            (b"content-length", str(len(body)).encode())]})
                elif message["type"] == "http.response.body" and not error_body_sent:
                    error_body_sent = True
                    await send({"type": "http.response.body", "body": body})
                return
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self._app(scope, bounded_receive, bounded_send)
        except _UploadStalled:
            # Raised outside multipart parsing, where nothing turns it into a
            # response. Answer here if no one has.
            if not response_started:
                await bounded_send({"type": "http.response.start"})
                await bounded_send({"type": "http.response.body"})
        finally:
            if lease is not None:
                lease.release()

    @staticmethod
    def _declared_length(scope: Scope) -> int:
        for name, value in scope.get("headers", ()):
            if name == b"content-length":
                try:
                    return int(value)
                except ValueError:
                    return 0  # malformed: let the server's own parsing reject it
        return 0


# Added before the security-headers middleware so that middleware wraps it and
# the 413 carries the same hardening header set as every other response.
app.add_middleware(_RequestSizeCeiling, max_bytes=_MAX_REQUEST_BYTES)


# Response hardening, applied to every route. Every script is an external
# same-origin static file — the upload forms' submit guard, the batch page's
# poller and the report buttons — and every asset is same-origin, so the policy stays strict: no
# inline script or style is required (the one inline style lives in app.css),
# the batch page's /batch/{id}/data fetch is same-origin, and the result
# page's collapsible preview rides back as a data: image — the only non-'self'
# source the policy allows. nosniff is what keeps a
# reflected filename in the /batch/{id}/data JSON from being sniffed as markup.
# HSTS carries no `preload` deliberately: this runs on a shared *.hf.space host,
# so preloading the registrable domain is not ours to claim; the host serves
# HTTPS only, so the app-emitted header is honored end to end (and is simply
# ignored over local plain-HTTP docker compose).
# Routes that take a visitor's file. Replay mode (the public demo) refuses them
# all before the body is read: the demo judges its own sample labels and
# nothing else. /review/start stays open, because it takes a report the app
# itself rendered, not a file.
_UPLOAD_ROUTES = {("POST", "/check"), ("GET", "/batch"), ("POST", "/batch"), ("POST", "/compare"),
                  ("POST", "/review/load")}


@app.middleware("http")
async def _replay_guard(request: Request, call_next):
    if (request.method, request.url.path.rstrip("/") or "/") in _UPLOAD_ROUTES and get_settings().replay_dir:
        return _error_page(request, "This demo checks its own sample labels only and takes no uploads. "
                           "Pick a sample on the front page.", 403)
    return await call_next(request)


_SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'self'; img-src 'self' data:; style-src 'self'; "
        "script-src 'self'; object-src 'none'; base-uri 'none'; "
        "frame-ancestors 'none'; form-action 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
    "Strict-Transport-Security": "max-age=31536000",
}


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in _SECURITY_HEADERS.items():
        response.headers[name] = value
    # Result pages, batch data and exports carry what was read off a label and
    # what was filed for it; none of it belongs in a shared machine's browser
    # cache or a proxy. Static assets stay cacheable. A route that set its own
    # policy keeps it.
    if not request.url.path.startswith("/static/") and "cache-control" not in response.headers:
        response.headers["Cache-Control"] = "no-store"
    return response


def _ctx(extra: dict) -> dict:
    return {"version": __version__, **extra}


def _preview_data_uri(image: bytes) -> str | None:
    """Nothing is stored: the app keeps no copy of the upload, so the preview
    the reviewer can expand rides back inside this response as a data: URI —
    downscaled and re-encoded, never the original bytes (a 5 MB scan would make
    a ~7 MB page). Returns None on any encoding failure: a rendered verdict
    must never be lost over a convenience image."""
    try:
        return "data:image/jpeg;base64," + base64.b64encode(preview_jpeg(image)).decode("ascii")
    except Exception:
        # Deliberately broad: whatever the re-encode throws, the answer is the
        # same — render the page without the preview section.
        logger.warning("Preview encoding failed; result page renders without it", exc_info=True)
        return None


def _report_page(
    request: Request,
    report: LabelReport,
    extraction: Extraction | None,
    elapsed: float | None = None,
    preview: str | None = None,
    filename: str | None = None,
    back_url: str = "/",
    back_label: str = "Check another label",
    checked_at: str | None = None,
    replay_source: str | None = None,
    application: Application | None = None,
) -> HTMLResponse:
    heading, summary = _VERDICT_COPY.get(report.verdict, ("Result", ""))
    display_verdict = report.verdict
    unchecked = sum(f.verdict == Verdict.NOT_EVALUABLE for f in report.findings)
    if report.verdict == Verdict.PASS and unchecked:
        heading = "Checks Incomplete"
        noun = "check" if unchecked == 1 else "checks"
        summary = (
            f"The checks that ran passed, but {unchecked} {noun} could not be evaluated. "
            "Review the unchecked findings below."
        )
        display_verdict = Verdict.NEEDS_REVIEW
    return _TEMPLATES.TemplateResponse(
        request,
        "result.html",
        _ctx(
            {
                "report": report,
                "heading": heading,
                "summary": summary,
                "display_verdict": display_verdict,
                "elapsed": elapsed,
                "extraction": extraction,
                "read_fields": [
                    (label, getattr(extraction, name)) for name, label in _READ_FIELDS
                ] if extraction is not None else [],
                "preview": preview,
                "filename": filename,
                "back_url": back_url,
                "back_label": back_label,
                "checked_at": checked_at,
                "replay_source": replay_source,
                "application": application,
                "saved_report": {"schema_version": 1, "app_version": __version__, "items": [{
                    "filename": filename or "single-label", "status": "done",
                    "checked_at": checked_at, "report": report.model_dump(mode="json"),
                }]},
            }
        ),
    )


def _error_page(request: Request, message: str, status: int = 200) -> HTMLResponse:
    return _TEMPLATES.TemplateResponse(
        request, "error.html", _ctx({"message": message}), status_code=status
    )


_OCR_READY: str | None = None


def _ocr_status() -> str:
    """Prove the local OCR engine actually loads on this host. Success is cached
    (the cost is paid once per process); a failure is re-probed on the next call,
    so one transient bad probe cannot report the engine dead for the life of the
    process. The vision wheels install cleanly and only fail at import, so 'it
    deployed' is not evidence that this works."""
    global _OCR_READY
    if _OCR_READY is not None:
        return _OCR_READY
    try:
        from PIL import Image

        from label_assay.extract.ocr import read_lines

        buffer = io.BytesIO()
        Image.new("RGB", (32, 32), "white").save(buffer, format="PNG")
        read_lines(buffer.getvalue())  # a blank image finds no text; loading is the point
        _OCR_READY = "ready"
        return _OCR_READY
    except Exception as exc:
        # The full exception (its type, message, and any filesystem paths it
        # names) stays in the server log; /health is unauthenticated, so the
        # public payload carries only a generic "failed" — the status is enough
        # for an uptime check or a reviewer to see the subsystem is degraded.
        logger.warning("OCR readiness probe failed", exc_info=exc)
        return "failed"


def _ocr_threads() -> int:
    from label_assay.extract.ocr import engine_options

    return engine_options().get("intra_op_num_threads", 0)


@app.get("/health")
def health() -> dict[str, object]:
    """Readiness of each subsystem, so an uptime check or a reviewer sees a
    degraded state rather than guessing from a generic error page."""
    rulebook = load_rulebook()
    settings = get_settings()
    ocr = _ocr_status()
    if replay_pack(settings) is not None:
        # The demo spends nothing and needs no key: ready means OCR is ready.
        return {"status": "ok" if ocr == "ready" else "degraded", "mode": "replay", "version": __version__,
                "rulebook_version": rulebook.version, "rulebook_rules": len(rulebook.rules),
                "ai_reader": "replayed", "samples": len(replay_pack(settings).samples), "ocr": ocr,
                "ocr_threads": _ocr_threads(), "instance": os.environ.get("HOSTNAME", "local")}
    spent = _BUDGET.exhausted()
    return {
        "mode": "live",
        # The top-level status must not contradict the subsystem fields below.
        # A spent daily budget refuses every check, so it is not "ok" either.
        # ai_reader says a key is present, not that the provider accepts it;
        # only a real check can show that (tools/verify_deploy.py runs one).
        "status": "ok" if ocr == "ready" and settings.reader_key() and not spent else "degraded",
        "budget": "exhausted" if spent else "available",
        "version": __version__,
        "rulebook_version": rulebook.version,
        "rulebook_rules": len(rulebook.rules),
        "ai_reader": "configured" if settings.reader_key() else "not-configured",
        "reader": settings.reader,
        "reader_model": settings.reader_model(),
        "ocr": ocr,
        # Threads one OCR read runs on; 0 means the engine sized its own pool
        # because every core is usable. On a host with a CPU quota this is the
        # quota, and a number near the host's core count here would explain a
        # slow scan (see extract/ocr.py).
        "ocr_threads": _ocr_threads(),
        # Which instance answered. Batch job state lives in this process, so the
        # app must run as a single instance; seeing two ids here means it does not.
        "instance": os.environ.get("HOSTNAME", "local"),
    }


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    pack = replay_pack(get_settings())
    if pack is not None:
        return _TEMPLATES.TemplateResponse(request, "replay.html", _ctx({"pack": pack}))
    return _TEMPLATES.TemplateResponse(request, "index.html", _ctx({}))


@app.get("/replay/samples/{sample_id}")
def replay_sample_image(sample_id: str) -> Response:
    pack = replay_pack(get_settings())
    sample = pack.sample(sample_id) if pack is not None else None
    if sample is None:
        return Response(status_code=404)
    return Response(sample.image, media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


@app.post("/check/sample", response_class=HTMLResponse)
async def check_sample(request: Request, sample_id: str = Form(...)) -> HTMLResponse:
    """Replay mode only: check one of the pack's sample labels against the
    application filed with it. The local OCR and the rules run on the real
    image; the reader's output is replayed from the pack."""
    pack = replay_pack(get_settings())
    sample = pack.sample(sample_id) if pack is not None else None
    if sample is None:
        return _error_page(request, "There is no such sample label.", 404)
    started = time.perf_counter()
    try:
        result = await asyncio.to_thread(check_label, sample.image, sample.application,
                                         extractor=pack.extractor(), log_context="replay")
    except ExtractionUnavailable as exc:
        # The same clean 503 page /check gives, not a server error.
        return _error_page(request, str(exc), 503)
    elapsed = time.perf_counter() - started
    preview = await asyncio.to_thread(_preview_data_uri, result.image)
    return _report_page(request, result.report, result.extraction, elapsed=elapsed, preview=preview,
                        filename=sample.title, back_label="Pick another sample",
                        checked_at=datetime.now(timezone.utc).isoformat(),
                        replay_source=pack.source, application=sample.application)


@app.post("/check", response_class=HTMLResponse)
async def check(
    request: Request,
    image: UploadFile,
    brand_name: str = Form(...),
    class_type: str = Form(...),
    fanciful_name: str = Form(""),
    source: str = Form(""),
    applicant_name: str = Form(""),
    origin: str = Form(""),
    rotation: str = Form("0"),
) -> HTMLResponse:
    # The multipart parser reports the spooled size; checking it before .read()
    # keeps an oversized upload from being materialized in memory first. The
    # post-read check stays as the fallback when no size is reported.
    if (image.size or 0) > _MAX_BYTES:
        return _error_page(request, "That image is larger than 5 MB. Use a smaller file.", 413)
    data = await image.read()
    if len(data) > _MAX_BYTES:
        return _error_page(request, "That image is larger than 5 MB. Use a smaller file.", 413)
    if not data.startswith(_MAGIC):
        return _error_page(request, "That file doesn't look like a PNG or JPEG image.", 415)
    turn = _ROTATION_CHOICES.get(rotation.strip())
    if turn is None:
        return _error_page(
            request,
            "That rotation choice wasn't recognized. Pick one of the options on the form.",
            422,
        )

    if source.strip().lower() not in ("", "domestic", "imported"):
        return _error_page(request, "That choice for domestic or imported wasn't recognized. "
                           "Pick one of the options on the form.", 422)
    application = Application(
        brand_name=brand_name.strip(),
        class_type=class_type.strip(),
        fanciful_name=fanciful_name.strip(),
        source=source,
        applicant_name=applicant_name.strip(),
        origin=origin.strip(),
    )
    started = time.perf_counter()
    try:
        # Off the event loop, exactly as the batch path runs it: check_label is
        # CPU-bound OCR plus a synchronous network call, and running it inline
        # would freeze every other request for its duration.
        result = await asyncio.to_thread(
            check_label,
            data,
            application,
            extractor=default_extractor(get_settings()),
            budget=_BUDGET,
            rotation=turn,
        )
    except ExtractionUnavailable as exc:
        # 503 so a monitor or scripted client can tell this failure from a
        # rendered verdict; the page itself is the same clean message either way.
        return _error_page(request, str(exc), 503)
    elapsed = time.perf_counter() - started  # the check's time; page assembly is not billed to it
    # The preview echoes result.image, not the raw upload: when the operator
    # stated a rotation, what renders back is exactly the raster that was judged.
    preview = await asyncio.to_thread(_preview_data_uri, result.image)
    return _report_page(request, result.report, result.extraction, elapsed=elapsed, preview=preview, filename=image.filename,
                        checked_at=datetime.now(timezone.utc).isoformat())


@app.get("/batch", response_class=HTMLResponse)
def batch_new(request: Request) -> HTMLResponse:
    return _TEMPLATES.TemplateResponse(
        request,
        "batch_upload.html",
        _ctx(
            {
                "max_files": batchmod.MAX_FILES,
                "max_mb": batchmod.MAX_TOTAL_DISK_BYTES // (1024 * 1024),
            }
        ),
    )


_TOO_LARGE_DETAIL = "This file is larger than 5 MB, so it was not checked. Use a smaller scan."
_CSV_TOO_LARGE = (
    "That applications file is larger than 5 MB. A batch of a few hundred "
    "applications is far smaller; check the file."
)

_SPOOL_CHUNK = 1024 * 1024


async def _spool_upload(upload: UploadFile) -> tuple[Path, int] | str:
    """Stream one batch upload to a named temp file, enforcing the 5 MB cap and
    the magic-byte check during the copy — the file is judged as it streams, so
    an oversized or non-image upload never lands whole anywhere. Returns the
    temp path and byte count, or the user-facing reason the file was rejected
    (with nothing left on disk)."""
    # Fast path: when the multipart parser reports a size, an oversized file is
    # refused before a single byte is copied.
    if (upload.size or 0) > _MAX_BYTES:
        return _TOO_LARGE_DETAIL
    first = await upload.read(_SPOOL_CHUNK)
    if not first:
        return "This file is empty, so it was not checked."
    if not first.startswith(_MAGIC):
        return "Not a PNG or JPEG image, so this file was not checked."
    handle = tempfile.NamedTemporaryFile(delete=False, prefix="label-assay-", suffix=".upload")
    path = Path(handle.name)
    copied = 0
    spooled = False
    try:
        with handle:
            chunk = first
            while chunk:
                copied += len(chunk)
                if copied > _MAX_BYTES:
                    return _TOO_LARGE_DETAIL
                handle.write(chunk)
                chunk = await upload.read(_SPOOL_CHUNK)
        spooled = True
        return path, copied
    finally:
        if not spooled:  # rejected mid-copy, or the read/write itself failed
            path.unlink(missing_ok=True)


def _batch_task_done(task: asyncio.Task) -> None:
    _BG_TASKS.discard(task)
    if task.cancelled():
        return
    exc = task.exception()
    if exc is not None:
        # A job-level crash leaves every pending item stuck; without this record
        # the traceback surfaces only as a GC-time warning, if at all.
        logger.error("Batch job task crashed", exc_info=exc)


@app.post("/batch")
async def batch_create(request: Request):
    # Starlette's default counts the optional CSV as one of its 1000 files.
    # Parse explicitly so 1000 images plus that CSV fit the advertised limit.
    async with request.form(max_files=batchmod.MAX_FILES + 1) as form:
        images = form.getlist("images")
        applications = form.get("applications")
        recover_rotation = form.get("recover_rotation")
        if (not images or any(not isinstance(image, StarletteUploadFile) for image in images)
                or (applications is not None and not isinstance(applications, StarletteUploadFile))
                or (recover_rotation is not None and not isinstance(recover_rotation, str))):
            return _error_page(request, "Choose PNG or JPEG label images and an optional CSV.", 422)
        return await _batch_create(request, images, applications, recover_rotation)


async def _batch_create(request: Request, images: list[StarletteUploadFile],
                        applications: StarletteUploadFile | None, recover_rotation: str | None):
    # The retry-sideways checkbox: checked by default on the form, and a
    # checked box is the only thing a browser sends — absence means unchecked.
    retry_sideways = recover_rotation is not None
    files: list[tuple[str, Path]] = []  # (filename, spooled temp path)
    rejected: list[tuple[str, str]] = []  # (filename, why the file was not checked)

    def reject(message: str, status: int) -> HTMLResponse:
        # Every early exit owns the spooled files it strands.
        batchmod.discard_spooled(path for _name, path in files)
        return _error_page(request, message, status)

    try:
        total = 0
        for upload in images:
            name = upload.filename or "label"
            # Each file streams to its own temp file with the 5 MB cap and the
            # magic-byte check applied during the copy, so a batch is never
            # materialized in memory — a worker later reads one file at a time.
            # The 5 MB cap also sits safely under the vision API's per-image
            # limit (~7.5 MB raw), so the extractor is never handed a payload
            # the API rejects for size.
            spooled = await _spool_upload(upload)
            if isinstance(spooled, str):
                rejected.append((name, spooled))
                continue
            path, size = spooled
            files.append((name, path))
            total += size
            if total > batchmod.MAX_TOTAL_DISK_BYTES:
                return reject(
                    "That batch is too large to process in one go. Split it into "
                    "smaller batches.",
                    413,
                )

        if not files:
            return reject("No PNG or JPEG images were uploaded.", 400)
        if len(files) > batchmod.MAX_FILES:
            return reject(
                f"A batch is limited to {batchmod.MAX_FILES} labels. Split it up.", 413
            )

        application_map: dict[str, Application] = {}
        csv_rows: int | None = None
        if applications is not None:
            if (applications.size or 0) > batchmod.MAX_CSV_BYTES:
                return reject(_CSV_TOO_LARGE, 413)
            raw = await applications.read()
            if len(raw) > batchmod.MAX_CSV_BYTES:
                return reject(_CSV_TOO_LARGE, 413)
            if raw:
                try:
                    application_map = batchmod.parse_application_csv(raw)
                except batchmod.ApplicationCSVError as exc:
                    return reject(str(exc), 415)
                csv_rows = len(application_map)

        uploaded_keys = {batchmod.pairing_key(name) for name, _ in files}
        if len(uploaded_keys) != len(files):
            return reject(
                "Two uploaded images use the same filename after ignoring folders and "
                "capitalization. Rename them and update the applications CSV to give "
                "each image a unique filename.",
                400,
            )
        if application_map and not uploaded_keys & set(application_map):
            # A CSV that matches nothing is a mistake (wrong column, wrong export),
            # not a smaller batch; running anyway would abstain on every brand check
            # with no hint why.
            return reject(
                "The applications CSV did not match any uploaded file name. The "
                "filename column must match the uploaded image names.",
                400,
            )

        try:
            extractor = default_extractor(get_settings())
        except ExtractionUnavailable as exc:
            return reject(str(exc), 503)
    except BaseException:
        # An unexpected failure anywhere above must not strand spooled files;
        # past this point run_job owns them and deletes as it goes.
        batchmod.discard_spooled(path for _name, path in files)
        raise

    job = batchmod.create_job([name for name, _ in files] + [name for name, _ in rejected])
    # Rejected files ride along as pre-completed error rows, so the results
    # table, the summary counts, and the CSV export account for every file the
    # user selected. They sit after the checkable files: run_job addresses
    # job.items positionally over `files`, so the leading indices must line up.
    for item, (_name, why) in zip(job.items[len(files) :], rejected):
        item.status, item.detail = "error", why
    if csv_rows is not None:
        job.csv_rows = csv_rows
        job.csv_unmatched = sum(1 for key in uploaded_keys if key not in application_map)
    lease = request.scope.get("label_assay.upload_lease")
    if lease is not None:
        lease.retain()
    try:
        task = asyncio.create_task(
            batchmod.run_job(
                job, files, extractor, _BUDGET, application_map, recover_rotation=retry_sideways
            )
        )
    except BaseException:
        if lease is not None:
            lease.release()
        batchmod.discard_spooled(path for _name, path in files)
        raise
    _BG_TASKS.add(task)
    task.add_done_callback(_batch_task_done)

    def release_batch(_task: asyncio.Task) -> None:
        # Also covers cancellation before run_job starts, when its own finally
        # block has not had a chance to take ownership of the files.
        batchmod.discard_spooled(path for _name, path in files)
        if lease is not None:
            lease.release()

    task.add_done_callback(release_batch)
    return RedirectResponse(f"/batch/{job.id}", status_code=303)


@app.get("/batch/{job_id}", response_class=HTMLResponse)
def batch_result(request: Request, job_id: str) -> HTMLResponse:
    if batchmod.get_job(job_id) is None:
        # Literally true of the store: finished results are kept for the most
        # recent batches only and are replaced as newer batches run, and a
        # server restart clears them (state is in-process).
        return _error_page(
            request,
            "That batch was not found. Results are kept for the most recent "
            "batches only, so older results are removed as new batches run.",
            404,
        )
    return _TEMPLATES.TemplateResponse(request, "batch_result.html", _ctx({"job_id": job_id}))


@app.get("/batch/{job_id}/data")
def batch_data(job_id: str) -> JSONResponse:
    job = batchmod.get_job(job_id)
    if job is None:
        return JSONResponse({"error": "not found"}, status_code=404)
    return JSONResponse(
        {
            "total": job.total,
            "done": job.done,
            "summary": job.summary(),
            "review_summary": {key: sum(i.review_status == key for i in job.items)
                               for key in ("pass", "needs_review", "fail", "error", "not_evaluable")},
            # null when no CSV was uploaded; counts when one was, so the page
            # can say how much of it actually paired with the uploaded files.
            "csv_rows": job.csv_rows,
            "csv_unmatched": job.csv_unmatched,
            "items": [
                {
                    "filename": i.filename,
                    "status": i.status,
                    "verdict": i.verdict,
                    "detail": i.detail,
                    "review_status": i.review_status,
                    "unchecked": i.unchecked,
                    "checked_at": i.checked_at,
                    "report_url": f"/batch/{job.id}/items/{index}"
                    if i.status == "done" and i.report is not None else None,
                }
                for index, i in enumerate(job.items)
            ],
        }
    )


@app.get("/batch/{job_id}/items/{item_index}", response_class=HTMLResponse)
def batch_item(request: Request, job_id: str, item_index: int) -> HTMLResponse:
    job = batchmod.get_job(job_id)
    if job is None or not 0 <= item_index < job.total:
        return _error_page(request, "That batch result was not found or has expired.", 404)
    item = job.items[item_index]
    if item.status == "pending":
        return _error_page(request, "That label is still being checked. Return to the batch shortly.", 409)
    if item.status == "error":
        return _error_page(request, item.detail or "Could not process this file.", 422)
    if item.report is None:
        return _error_page(request, "The full report for that label is unavailable.", 404)
    return _report_page(
        request, item.report, extraction=None, filename=item.filename,
        back_url=f"/batch/{job.id}", back_label="Back to batch",
        checked_at=item.checked_at,
    )


@app.get("/batch/{job_id}/export.json")
def batch_json(job_id: str) -> JSONResponse:
    job = batchmod.get_job(job_id)
    if job is None:
        return JSONResponse({"error": "batch not found or expired"}, status_code=404)
    if not job.finished:
        return JSONResponse(
            {"error": "This batch is still running. Download the report when it finishes."},
            status_code=409,
        )
    return JSONResponse(
        {
            "schema_version": 1,
            "app_version": __version__,
            "job_id": job.id,
            "total": job.total,
            "done": job.done,
            "finished": job.finished,
            "csv_rows": job.csv_rows,
            "csv_unmatched": job.csv_unmatched,
            "items": [
                {
                    "filename": item.filename,
                    "status": item.status,
                    "verdict": item.verdict,
                    "detail": item.detail,
                    "checked_at": item.checked_at,
                    "report": item.report.model_dump(mode="json") if item.report else None,
                }
                for item in job.items
            ],
        },
        headers={"Content-Disposition": f'attachment; filename="label-assay-{job.id}.json"'},
    )


@app.get("/batch/{job_id}/print", response_class=HTMLResponse)
def batch_print(request: Request, job_id: str) -> HTMLResponse:
    job = batchmod.get_job(job_id)
    if job is None:
        return _error_page(request, "That batch was not found or has expired.", 404)
    if not job.finished:
        return _error_page(request, "The batch is still running. Print the report when it finishes.", 409)
    return _TEMPLATES.TemplateResponse(request, "batch_print.html", _ctx({"job": job}))


@app.get("/compare", response_class=HTMLResponse)
def compare_form(request: Request) -> HTMLResponse:
    return _TEMPLATES.TemplateResponse(request, "compare.html", _ctx({}))


@app.post("/compare", response_class=HTMLResponse)
async def compare_saved(request: Request, before_file: UploadFile, after_file: UploadFile,
                        before_index: int = Form(0), after_index: int = Form(0)) -> HTMLResponse:
    try:
        saved = []
        for upload, index in ((before_file, before_index), (after_file, after_index)):
            content = await upload.read(_MAX_BYTES + 1)
            if len(content) > _MAX_BYTES:
                raise ValueError("Each saved report must be no larger than 5 MB.")
            saved.append(read_saved_report(content, index))
        comparison = compare_reports(*saved)
    except ValueError as exc:  # every ValueError raised above carries text written for the page
        return _error_page(request, str(exc), 422)
    finally:
        await before_file.close()
        await after_file.close()
    return _TEMPLATES.TemplateResponse(request, "comparison.html", _ctx({
        "comparison": comparison, "compared_at": datetime.now(timezone.utc).isoformat(),
    }))


@app.get("/batch/{job_id}/export.csv")
def batch_csv(job_id: str) -> Response:
    job = batchmod.get_job(job_id)
    if job is None:
        return Response("batch not found", status_code=404, media_type="text/plain")
    if not job.finished:
        # Same rule as the JSON export: half a batch must not leave here
        # looking like a finished one, with pending rows and empty verdicts.
        return Response("This batch is still running. Download the CSV when it finishes.",
                        status_code=409, media_type="text/plain")
    # After the summary columns, one column per rulebook rule (headers are the
    # stable rule ids, in loader order): an importer reconciling hundreds of
    # applications needs the per-check grid, not just the worst finding's
    # headline. A cell is empty when that rule produced no finding for the row —
    # an error row, or a rule that did not apply to the label's class.
    rule_ids = [rule.id for rule in load_rulebook().rules]
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["filename", "status", "verdict", "detail", *rule_ids])
    for item in job.items:
        # Every data cell is neutralized, not just the filename: a finding's
        # detail can echo filed application text, and uniform treatment keeps a
        # later contract change from quietly reintroducing an unescaped cell. The
        # header row is fixed literals plus repo-owned rule ids, so it is not a
        # sink. See batch.neutralize_csv_cell for the CWE-1236 rationale.
        row = [item.filename, item.status, item.verdict or "", item.detail or ""]
        row += [item.rule_verdicts.get(rule_id, "") for rule_id in rule_ids]
        writer.writerow([batchmod.neutralize_csv_cell(cell) for cell in row])
    return Response(
        buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="label-assay-{job_id}.csv"'},
    )
