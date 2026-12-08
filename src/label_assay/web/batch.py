"""Batch processing — many labels through the engine with bounded concurrency.

The 5-second promise is a per-label interactive target; a batch is minutes, so
labels are fanned out (bounded) and their rows land as they finish, rather than
one request blocking on all of them. Uploads are spooled to named temp files at
create time and a worker reads one file's bytes only while processing its item,
so the whole drop is never in memory at once. Peak memory scales with the
concurrency, not the batch size — but the per-worker cost is a decoded raster,
not the compressed upload: an image is decoded before it is downscaled for the
vision call, so a single file at the ``images._MAX_PIXELS`` ceiling (40 MP) holds
~160 MB of raster while it runs, and up to ``_CONCURRENCY`` of those overlap. Size
``_CONCURRENCY`` and ``images._MAX_PIXELS`` against the smallest target instance's
memory, not against the 5 MB per-file upload cap. Job state is in-memory and
single-instance, and it is bounded: finished jobs are kept for the most recent
``_MAX_FINISHED_JOBS`` only, evicted oldest-first as new jobs are created, so
the store cannot grow for the life of the process (running jobs are never
evicted). Fine for a prototype on one always-on machine; a production
deployment would use a shared job store with a real expiry policy.

A batch is labels *plus the data filed on their applications* — importers submit
applications, not loose artwork. The application data arrives as a CSV keyed by
filename, so each label is checked against its own filed application row. Labels
with no matching CSV row still run every label-internal check; only the
brand-vs-application comparison reports not-evaluable for those.
"""

from __future__ import annotations

import asyncio
import csv
import io
import logging
import re
import uuid
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from label_assay.domain.models import Application, LabelReport, Verdict
from label_assay.extract.base import ExtractorPort
from label_assay.web.budget import DailyBudget
from label_assay.web.service import ExtractionUnavailable, check_label

# A file count is not the real constraint, so it is not the real bound. What
# actually limits a batch is disk (total spooled upload) and money (the daily
# budget), and both are enforced separately. This is a sanity ceiling with room
# well above the stated peak volume, so a larger test run is answered rather
# than refused.
MAX_FILES = 1000
# Total DISK spooled per batch, not memory: uploads stream to temp files and
# each worker holds one file's bytes at a time. At the 5 MB per-file cap this
# covers a full 300-label drop (~1.5 GB) in one upload; past it, the drop is a
# mistake or an attack, not a bigger batch.
MAX_TOTAL_DISK_BYTES = 1600 * 1024 * 1024
# The applications CSV for a few hundred labels is tens of kilobytes; matching
# the per-image cap gives ~200x headroom while keeping the read bounded.
MAX_CSV_BYTES = 5 * 1024 * 1024
_CONCURRENCY = 6
# Batch items run on their own thread pool, not asyncio.to_thread. to_thread
# borrows the event loop's default executor — the one the interactive /check
# handler also needs — and that executor is only cpu_count + 4 threads wide: on
# a small host, _CONCURRENCY in-flight batch items can occupy every thread, and
# an interactive check then queues for a thread before it ever reaches the OCR
# priority gate. A dedicated pool keeps the interactive path's executor free
# regardless of host size.
_WORKERS = ThreadPoolExecutor(max_workers=_CONCURRENCY, thread_name_prefix="batch")

logger = logging.getLogger(__name__)

_WORST_FIRST = {"fail": 0, "needs_review": 1, "not_evaluable": 2, "pass": 3}


class ApplicationCSVError(ValueError):
    """The applications upload is not readable as CSV (a binary file picked by
    mistake, for example). The message is safe to show a user."""


# One owner for the not-a-CSV message: both raise sites in parse_application_csv
# (binary header bytes, csv module error) deliberately share this wording.
_NOT_A_CSV = (
    "That applications file could not be read as a CSV. Export the "
    "spreadsheet as a .csv file and try again."
)


@dataclass
class BatchItem:
    filename: str
    status: str = "pending"  # pending | done | error
    verdict: str | None = None
    detail: str | None = None
    # Rule id -> that finding's verdict string, for the CSV export's per-rule
    # grid. Verdicts only — the finding detail prose stays out, and /batch/{id}/data
    # does not serialize this map: the on-page table renders nothing per-rule, so
    # carrying it would grow every poll for no reader. Empty on error rows and
    # for rules that produced no finding.
    rule_verdicts: dict[str, str] = field(default_factory=dict)
    # Evidence for the detail page and full export; no image or extraction.
    # Shares the job store's bounded retention and is omitted from polling JSON.
    report: LabelReport | None = None
    checked_at: str | None = None

    @property
    def unchecked(self) -> bool:
        return any(f.verdict == Verdict.NOT_EVALUABLE for f in self.report.findings) if self.report else "not_evaluable" in self.rule_verdicts.values()

    @property
    def review_status(self) -> str:
        if self.status == "error":
            return "error"
        if self.status == "pending":
            return "pending"
        if self.verdict == "pass" and self.unchecked:
            return "not_evaluable"
        return self.verdict or "not_evaluable"


@dataclass
class BatchJob:
    id: str
    items: list[BatchItem] = field(default_factory=list)
    # CSV pairing observability: None when no applications CSV was uploaded;
    # otherwise how many rows parsed and how many uploaded labels found no row.
    csv_rows: int | None = None
    csv_unmatched: int | None = None

    @property
    def total(self) -> int:
        return len(self.items)

    @property
    def done(self) -> int:
        return sum(1 for i in self.items if i.status != "pending")

    def summary(self) -> dict[str, int]:
        counts = {"pass": 0, "needs_review": 0, "fail": 0, "error": 0, "not_evaluable": 0}
        for item in self.items:
            if item.status == "error":
                counts["error"] += 1
            elif item.verdict in counts:
                counts[item.verdict] += 1
        return counts

    @property
    def finished(self) -> bool:
        """Every item has reached a terminal state (done or error). A job whose
        task crashed leaves items pending and reads as still running; that is a
        logged bug (see ``app._batch_task_done``), not a retention state."""
        return self.done == self.total


_JOBS: dict[str, BatchJob] = {}
# Finished jobs kept, newest-first. Without a bound the store grows for the
# life of the process — one result page per batch ever run. Eviction happens
# at create time, in dict insertion order (creation order), and only ever
# touches finished jobs: a running job's state is live and is never dropped.
_MAX_FINISHED_JOBS = 50


def get_job(job_id: str) -> BatchJob | None:
    return _JOBS.get(job_id)


def _evict_finished_jobs() -> None:
    finished = [job_id for job_id, job in _JOBS.items() if job.finished]
    excess = len(finished) - _MAX_FINISHED_JOBS
    for job_id in finished[: max(0, excess)]:
        del _JOBS[job_id]


def create_job(filenames: list[str]) -> BatchJob:
    # The full 128-bit uuid4 hex: the results URL is the only handle on a
    # batch, so the id must not be guessable within the retention window.
    job = BatchJob(id=uuid.uuid4().hex, items=[BatchItem(filename=n) for n in filenames])
    _JOBS[job.id] = job
    _evict_finished_jobs()
    return job


def _headline(report: LabelReport) -> str:
    if report.verdict == Verdict.PASS:
        # A PASS with abstentions is not "all checks passed" — the common batch
        # case is a label with no application row, where the brand comparison
        # never ran. Say so, using the finding's own user-readable detail.
        skipped = [f for f in report.findings if f.verdict is Verdict.NOT_EVALUABLE]
        if not skipped:
            return "All automated checks passed."
        if len(skipped) == 1:
            return f"All checks that could run passed. Not checked: {skipped[0].detail}"
        return f"All checks that could run passed; {len(skipped)} checks could not be evaluated."
    worst = min(report.findings, key=lambda f: _WORST_FIRST.get(f.verdict.value, 9), default=None)
    return worst.detail if worst else "No findings."


def pairing_key(filename: str) -> str:
    """The case- and path-insensitive form used to pair a label with its CSV
    row. Importers' spreadsheets disagree with filesystems about case and folder
    prefixes often enough that an exact string match silently unpairs real
    batches ("Label1.PNG" vs "label1.png", "labels/x.png" vs "x.png")."""
    return PurePosixPath(filename.replace("\\", "/")).name.casefold()


def _source_cell(value: str | None, line: int) -> str:
    text = (value or "").strip().lower()
    if text not in ("", "domestic", "imported"):
        raise ApplicationCSVError(
            f"CSV line {line}: source must be 'domestic', 'imported' or empty, not '{value.strip()}'."
        )
    return text


def parse_application_csv(data: bytes) -> dict[str, Application]:
    """Map pairing_key(filename) -> the application filed for it.

    Expected columns: filename, brand_name, class_type. Optional: fanciful_name,
    source (domestic or imported), applicant_name, origin.
    Headers are matched case-insensitively. A CSV whose headers carry no
    filename column raises — accepting it would silently ignore the whole file
    and abstain on every brand comparison with no hint why. A row without a
    filename is skipped rather than failing the whole batch.
    """
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ApplicationCSVError(
            f"{_NOT_A_CSV} Save the applications file as CSV UTF-8 and try again."
        ) from exc
    reader = csv.DictReader(io.StringIO(text))
    applications: dict[str, Application] = {}
    # Binary content (an image or spreadsheet picked into the CSV field) makes
    # the csv module itself raise — reading fieldnames consumes the first row,
    # so that access sits inside the try as well.
    try:
        if not reader.fieldnames:
            return {}
        # "Brand Name" and "brand-name" are the same column as brand_name: a
        # spreadsheet's header style must not silently unpair the whole file.
        header = [re.sub(r"[\s-]+", "_", (name or "").strip().lower()) for name in reader.fieldnames]
        # Undecodable or control bytes in the header row mean a binary file, not
        # a CSV with the wrong columns — say so instead of "no filename column".
        if any("�" in name or any(ord(ch) < 32 for ch in name) for name in header):
            raise ApplicationCSVError(_NOT_A_CSV)
        seen_columns: set[str] = set()
        for name in header:
            if name and name in seen_columns:
                raise ApplicationCSVError(
                    f"Duplicate column '{name}' in the applications CSV. Keep one column "
                    "for each field; column names ignore capitalization and outer spaces."
                )
            seen_columns.add(name)
        reader.fieldnames = header
        if "filename" not in header:
            raise ApplicationCSVError(
                "The applications file has no 'filename' column. Expected columns: "
                "filename, brand_name, class_type."
            )
        if "brand_name" not in header:
            # Without it every brand comparison abstains and the results read
            # as if nothing was wrong with the file.
            raise ApplicationCSVError(
                "The applications file has no 'brand_name' column, so no brand could be "
                "compared. Expected columns: filename, brand_name, class_type."
            )

        for row in reader:
            if None in row:
                raise ApplicationCSVError(
                    f"CSV line {reader.line_num} has more cells than the header. "
                    "Put fields containing commas in double quotes."
                )
            filename = (row.get("filename") or "").strip()
            if not filename:
                continue
            key = pairing_key(filename)
            if key in applications:
                raise ApplicationCSVError(
                    f"CSV line {reader.line_num} uses the same filename '{filename}' "
                    "as another row. Keep one application row per image; filename "
                    "matching ignores folders and capitalization."
                )
            applications[key] = Application(
                brand_name=(row.get("brand_name") or "").strip(),
                class_type=(row.get("class_type") or "").strip(),
                # Optional column: an absent header and an empty cell both mean
                # no fanciful name was filed.
                fanciful_name=(row.get("fanciful_name") or "").strip(),
                applicant_name=(row.get("applicant_name") or "").strip(),
                origin=(row.get("origin") or "").strip(),
                source=_source_cell(row.get("source"), reader.line_num),
            )
    except csv.Error as exc:
        raise ApplicationCSVError(_NOT_A_CSV) from exc
    return applications


# A cell whose text begins with one of these is read as a formula by spreadsheet
# software, so a user-controlled value that leads with one is evaluated when the
# downloaded export is opened — exfiltrating data (HYPERLINK/WEBSERVICE) or
# invoking a command (DDE). That is CSV injection (CWE-1236). csv.writer quotes
# embedded delimiters, quotes and newlines, but a formula lead is orthogonal to
# CSV structure and it does nothing about it.
_CSV_FORMULA_LEADS = ("=", "+", "-", "@", "\t", "\r", "\n")


def neutralize_csv_cell(value: str) -> str:
    """Return ``value`` safe to write into an exported CSV cell. A value that
    begins with a formula lead is forced to text with a leading apostrophe (the
    marker a spreadsheet consumes on open); an ordinary value — a filename like
    ``x.png`` — is returned unchanged."""
    if value and value[0] in _CSV_FORMULA_LEADS:
        return "'" + value
    return value


def discard_spooled(paths: Iterable[Path]) -> None:
    """Best-effort deletion of spooled upload files. Missing files are fine
    (each worker already deletes its own); a file the OS still holds open is
    logged rather than raised, so cleanup can never crash a job."""
    for path in paths:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            logger.warning("Could not delete spooled upload %s", path)


def _check_spooled(
    path: Path,
    application: Application,
    extractor: ExtractorPort,
    budget: DailyBudget | None,
    recover_rotation: bool,
    log_context: str,
) -> LabelReport:
    # One file's bytes live in memory only for the duration of its own check;
    # background=True lets an interactive check jump the OCR queue. The batch
    # row shows a one-line headline, so the extraction rides no further here.
    return check_label(
        path.read_bytes(),
        application,
        extractor=extractor,
        budget=budget,
        background=True,
        recover_rotation=recover_rotation,
        log_context=log_context,
    ).report


async def run_job(
    job: BatchJob,
    files: list[tuple[str, Path]],
    extractor: ExtractorPort,
    budget: DailyBudget | None = None,
    applications: dict[str, Application] | None = None,
    recover_rotation: bool = True,
) -> None:
    # ``recover_rotation`` mirrors the upload form's retry-sideways checkbox:
    # on by default (a fire-and-forget batch can afford the bounded retry for
    # a sideways-printed warning), off for maximum throughput.
    semaphore = asyncio.Semaphore(_CONCURRENCY)
    applications = applications or {}
    in_flight: set[asyncio.Future] = set()

    async def process(index: int, name: str, path: Path) -> None:
        async with semaphore:
            item = job.items[index]
            future = None
            # An unmatched label still gets every label-internal check; only the
            # brand comparison abstains.
            application = applications.get(pairing_key(name), Application())
            try:
                # The timing line's context is the same job id + item index the
                # error records use — never the uploaded filename.
                future = asyncio.get_running_loop().run_in_executor(
                    _WORKERS,
                    _check_spooled,
                    path,
                    application,
                    extractor,
                    budget,
                    recover_rotation,
                    f"Batch job {job.id} item {index}",
                )
                in_flight.add(future)
                try:
                    # Cancelling the asyncio task cannot stop its worker thread.
                    # Keep the future observable so job cleanup can await it.
                    report = await asyncio.shield(future)
                finally:
                    if future.done():
                        in_flight.discard(future)
                item.verdict = report.verdict.value
                item.detail = _headline(report)
                item.rule_verdicts = {f.rule_id: f.verdict.value for f in report.findings}
                item.report = report
                item.checked_at = datetime.now(timezone.utc).isoformat()
                item.status = "done"
            except ExtractionUnavailable as exc:
                # Expected degradation (no key, budget, reader down) — but the
                # chained cause is the only server-side trace, so record it.
                # Job id + item index, never the uploaded filename: filenames
                # are user data and the no-label-content-in-logs posture covers
                # them too; the index resolves to the row on the results page.
                logger.warning("Batch job %s item %d: %s", job.id, index, exc, exc_info=exc)
                item.status, item.detail = "error", str(exc)
            except Exception:  # never let one bad file sink the batch
                # A genuine pipeline bug lands here looking identical to a bad
                # file; the log record is what tells them apart.
                logger.exception("Batch job %s item %d: unhandled error", job.id, index)
                item.status, item.detail = "error", "Could not process this file."
            finally:
                # A cancelled asyncio task cannot stop a worker that has yet
                # to open this file. The outer cleanup waits for that worker.
                if future is None or future.done():
                    discard_spooled([path])

    try:
        await asyncio.gather(*(process(i, name, path) for i, (name, path) in enumerate(files)))
    finally:
        # Belt over the per-item braces: a cancelled job (shutdown mid-batch)
        # must not strand hundreds of temp files on disk. Threads cannot be
        # cancelled; wait for their file reads before the final cleanup and
        # before releasing the job's admission slot.
        if in_flight:
            await asyncio.gather(*in_flight, return_exceptions=True)
        discard_spooled(path for _name, path in files)
