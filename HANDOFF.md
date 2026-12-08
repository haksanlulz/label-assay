### 2026-12-08 — Blind review of PRs #10 to #14, and the fixes (Opus 5.5)

**Status:** All five merged into main, in order #10 to #14 (final merge e8a252e, CI green; 721 tests and 14 evaluation cases passed before the last push). Then #15 (inverted country names, 37709a9), #16 (recorded demo, 781f80e) and Dependabot #9 (setup-uv 10.4.2, 0895d82). No PR open; main CI green at 0895d82.

A blind read (Codex gpt-6.1-sol, history stripped) of the merged stack found 26 issues; all reproduced. 25 are fixed test-first on the PR that owns the code: #10 357e70f (reread key keeps `. , / %`), #11 12353d6 (picker accepts the review record), #12 f454930 (replay 503), #13 23b2c6e (spend cap reserves each call's worst case; one process meter; usage log without a cap), #14 151e82b (18 rule fixes, see its commit). Suites: #12 520, #13 545, #14 673, all five merged 713. Demo set: 14 of 14 expected verdicts.

**Decided (operator, 2026-12-08: "Review unlisted (b)"):** with no origin filed, the country read must name a state on the State Department's "Independent States in the World" (fact sheet August 11, 2026, fetched 2026-12-08), else review. Done on #14 in cba9783 (681 passed, CI green). Labels printing "South Korea", "The Bahamas", "Holland", "Scotland" or "PRC" go to review: the source lists "Korea, South", "Bahamas, The" and long forms only.

**Merged:** conflicts in CHANGELOG (both sections kept), `web/service.py` imports (both kept) and `verify/confidence.py` (#14's `_NUMERIC_FIELDS` and #10's `_NUMBER` kept).

**Open:**
- ~~Whether to read the source's inverted names ("Korea, South", "Bahamas, The") in label order ("South Korea", "The Bahamas").~~ Resolved (operator: "Yeah"): #15, merged as 37709a9.
- ~~The demo recording with `gpt-6.2-sol` needs the operator's approval of the paid run.~~ Approved by the operator 2026-12-08 and recorded: 14 of 14 expected verdicts, all fields match ground truth, $0.2017 (`docs/evaluation/demo-gpt-6.2-sol-2026-12-08/`).

### 2026-12-07 — Scope ruled: daily-driver tool, then two demos (Fable 5.2)

**Status:** Ruled, not started.

**Ruling (operator, 2026-12-07, verbatim):** "basically as if i was really doing this as a standalone tool for official everyday government use, the goal would be for this to be usable and up to snuff as a daily driver tool". The original five-day limit no longer applies ("we don't care about the gov's contraints to a week, let's get it fully working first for the sake of a demo").

**In scope, all four chosen:**
1. Wine (27 CFR Part 4) and malt (Part 7) per-class rules and citations; today the brand and alcohol rules cite Part 5 only.
2. Missing field checks: net contents and class/type are read but no rule uses them; bottler name and address and country of origin are not read.
3. Fewer needless reviews: in the 2026-11-10 run 24 of 50 compliant labels were held because OCR did not confirm the warning word for word. Raise the pass rate with no new false pass.
4. Ship the local-only features: revision compare, human review records, the offline evaluation gate in CI.

**Demos, after the app is finished:** a replay mode on the free Space (real rules engine and OCR, model step replayed, no API spend) and a recorded demo on studioegregori.com built from a kept run.

**Repo state:** `haksanlulz/label-assay` unarchived 2026-12-07 on the operator's word (`gh repo view` reads `PUBLIC archived=false`). The hosted Space answered 503 the same day; restarting it is the operator's account.

**Unchanged rule:** every regulatory value is verified against eCFR or the U.S. Code, never taken from a model.

### 2026-11-12 — Why live checks ran 7 to 8 s, and the 100 labels re-scored (Fable 5.2)

Three code commits on `a2160cb`, merged to `main` and pushed on 2026-11-12 (owner's call). **Deployed and timed on the Space the same day:** `/health` answered `ocr_threads: 2` about 30 s after the workflow went green, `tools/verify_deploy.py` passed against the live URL (3.9 s on the instance), and 22 live checks over the 11 registry labels took a median 3.5 s and at most 3.9 s from a client, none over 5 s. The filing with the misprinted heading took 3.5 and 3.7 s; it had taken 6.9 to 8.4 s on the build before.

- **Speed.** The OCR engine (onnxruntime under RapidOCR) sizes its thread pool from the machine's core count. In a container held to two CPUs that is one spinning thread per host core. Reproduced in the built image with `--cpus=2` on a sixteen-core machine, 11 registry labels through `/check`: median 6.9 s, longest 15.4 s, ten of eleven over 5 s. With the pool sized to the quota: median 3.5 s, longest 4.2 s, none over. OCR alone: 6.85 s a label down to 1.41 s, identical text. `extract/ocr.py` reads the cgroup quota; `OCR_THREADS` overrides; `/health` shows `ocr_threads`. The Space applies its limit the same way: see the live figures above.
- **Reader.** The reply is 0.5 s to first token and the rest generation, about 125 tokens a second; a JPEG upload changed nothing. The warning's value slot is now told to stay null (372 to 345 output tokens at the median). Local checks on the 11 registry labels: median 3.7 s and longest 4.9 s before, 3.3 s and 3.9 s after.
- **Scored run.** `docs/evaluation/synthetic-100-2026-11-12/`: 0 false passes, 0 false fails; compliant 35 passed and 15 held, defective 37 failed and 13 held. The old request held roughly one label in five on the warning at random (18 of 100 in the first old-code run): in 13 of 40 old-style calls the reader wrote a summary in the value slot, which failed the scan cross-check though the quote matched. Two old-code runs agreed in total (27/23, 26/24) and swapped 15 labels between them; three new-code runs differ by one label.

Validation: `pytest -m "not live"` 497 passed; ruff clean. The first thread commit (`5500ed2`) fails the deciding-layer import scan; `801fc6c` fixes it, so squash or keep both.

Not done:
- README and DESIGN still say the deployed instance has not been timed with the change.
- The site figure says "Checked in 6.9 s"; it can be retaken now.
- Batch throughput on the Space (README: 2.1 s a label) was measured on the old pool and not re-measured.
- The uptime probe's speed check is still a warning. Revisit once the Space's time is known.
- The reader still corrects a misprinted word some of the time (one label of 100 moved between runs on it).
- Live tests not run. About 770 paid reader calls were made for these measurements, 600 of them the six 100-label runs.

### 2026-11-12 — Audit with refuters, and the fixes it led to (Fable 5.2)

Merged to `main` and pushed to GitHub on 2026-11-12 (owner's call, including `/review` and `/compare` going public). **Deployed on the fourth workflow run**, after the owner replaced the Space token: the Space served 0.2.0 about 50 s after the workflow went green, and `tools/verify_deploy.py` then passed against the live URL (served rulebook `d0550ba69224`, all four rules present and evaluated, 3.4 s on the instance for `label_011.png`). The misprinted filing through the live `/check`: held for review, the note names GOVERNMENT read as GOVERMENT, bold "borderline (ratio 1.25)", alcohol content compliant; that label took 8.4 s on the instance, over the 5-second target. `/review` and `/compare` answer 200; `/sample` 404. The three earlier runs: the first stopped at the dependency audit (pillow 12.3.0, fixed by moving the lock to 13.0.0 with certifi); the second failed one new test that assumed Windows behaviour for deeply nested JSON (the test was loosened, no app change); the third passed the Linux suite and failed at the push to the Space with "Invalid username or password": the `HF_TOKEN` repository secret is no longer accepted.
Start: a TTB-approved filing whose heading is printed `GOVERMENT WARNING` (`tests/fixtures/cola/cola_24100001000120.png`) came back "needs review" with no pointer. The reader had written the correct text; the scan had read the misprint at 0.98 confidence and that was thrown away. A held warning now names the words the scan read differently. The reader was not fixed: it corrects the misprint 3 of 3 times on the shipped prompt, with a letter-by-letter instruction, and on `claude-haiku-5-5`. The prompt is unchanged; the live test recording this is marked xfail.

Then an audit: five read-only lanes (readers, deciding layer, server, pages, tooling), each finding checked by two refuters. 122 findings; 90 confirmed by both, 2 refuted. Fixed here, each reproduced as a failing test first:

- Deciding layer: a reader slip no longer fails a label the scan read correctly; a recited warning no longer passes over words added on the statement's own line; decimal commas parse (`11,5%` was read as 5%, `40,0% ... 80 PROOF` failed); the heading locator no longer raises; a demoted finding keeps its differences.
- Readers: 16-bit grayscale scans were blank to both readers; transparent artwork was black to the scan; `DAILY_BUDGET_USD=nan` switched the spend bound off.
- Checks that could not fail: live tests skipped on a rejected key; `verify_deploy.py` accepted a page missing rules and never compared the time to the 5-second target; `eval_cola.py` always exited 0; the batch cancel test never cancelled anything (now fails with the cleanup removed). New import scan for the deciding layer, with a planted-fault test.
- Server: the CSV export served unfinished batches; a CSV headed "Brand Name" silently skipped every brand check; `/compare` printed the interpreter's stack message.
- Pages: the batch table was rebuilt every 1.5 s, dropping keyboard focus and re-announcing three live regions; polling had no back-off; script-only buttons showed without scripting. `tools/browser_check.cjs` drives these in Chromium, Firefox and WebKit; the old script fails it in all three.

Validation: `pytest -m "not live"` 448 passed; ruff clean; offline gate 14 cases / 56 decisions unchanged; browser check passes in three engines. The new added-words hold fires on 0 of 20 committed labels whose statement scans exactly. Nine paid reader calls during the reader experiments.

Second round, same day, same branch (reproduced red at `2cf4862`: 17 of 29 tests):

- A crash inside the bold check is held for review; it used to be "not evaluated", which does not block a pass.
- Beverage class is read from whole words with spirit words first (`Porter` was wine, `Imported Vodka` was wine, `Single Malt Scotch Whisky` was malt). No verdict changes today: every shipped rule applies to all classes.
- The rulebook loader refuses unknown keys, a field the reader does not extract, a verbatim rule without reference text, an unknown or empty class list, and duplicate ids. The shipped rulebook loads unchanged, version `d0550ba69224`.
- `/health` reports `budget` and goes degraded when the day's budget is spent. `ai_reader` still means a key is present, not that it works.
- A request body that stops arriving, or arrives a byte at a time, is abandoned with 408 and gives its upload slot back (30 s idle; 120 s in all, 900 s for a batch).
- The container's `/app` is owned by root. Built and run locally: starts, OCR ready, uid 10001, cannot write `/app/src` or `/app/.venv`, can write `/tmp` and its home.
- Pages and JSON carrying label data are sent `Cache-Control: no-store`; static assets are not. Each page has its own title; focus rings use `:focus-visible`; the pressed filter chip is marked under forced colours; comparison headers carry `scope`.
- The reader names a reply cut off at the token limit or declined, instead of reporting a schema error.
- Workflows: both declare `permissions: contents: read`; the deploy gate installs with `--locked`; the uptime probe requires the headline status, fails on a verdict other than pass or review for its compliant fixture, and fails when the timing line is missing. These three files were parsed, not run.

Validation after round two: `pytest -m "not live"` 481 passed; ruff clean; offline gate unchanged; `uv lock --check` clean; the browser check passes again in all three engines.

Not done:
- The 2026-11-10 scored run describes `c515dc3`. The verdict logic has changed since (three new holds, one fail turned into a hold); the 100 labels have not been re-run on it.
- The live tests were not run after the change that makes a rejected key fail them.
- `hf-deploy.yml` still goes green on the push without waiting for the Space. Closing that needs `/health` to name the build it is serving; the rulebook version alone cannot tell a new build from the old one still answering.
- The uptime probe's speed check is still a warning: the first model call after an idle stretch has measured 8.9 s, so a hard limit there would page on a known condition.
- `/review` and `/compare` were described as local candidates while mounted unconditionally. Owner's call 2026-11-12: they ship with this push, and the README now says so.
- No rate limit on the paid `/check` route beyond the daily budget.
- About 60 confirmed findings are untouched, nearly all low severity. The full list with both refuters' notes is outside this repo.
- README line on code size is still the older dated figure.

### 2026-11-10 — A 100-label scored run with a kept ledger (Fable 5.2)

DESIGN cited a 2026-07-17 100-label run as 49 defective and 51 compliant with "19 passed, 31 abstained". Those two numbers cover 50 of the 51, and no per-label results from that run exist in the repo or its history. Operator ruling: re-run and keep the ledger. A fresh corpus (`make_test_labels.py --seed 20261110 --count 100`) went through `/batch` on a local instance at `c515dc3` with the live reader: 0 false passes across 50 defective labels (36 failed, 14 held), 0 false fails across 50 compliant ones (26 passed, 24 held), no processing errors. `docs/evaluation/synthetic-100-2026-11-10/` holds the ledger, manifest and applications; `tools/score_batch.py` is the scorer; DESIGN cites this run and says what the earlier one lacked.

Not changed: the README's 300-label paragraph. That run's per-label results were not kept either; it has no arithmetic gap, but it is equally unreproducible from the record. The 24 holds on compliant labels are mostly warning corroboration and borderline heading weight (see the ledger's `detail` column).

Validation: `uv run pytest -q` 379 passed, 3 skipped; ruff check and format clean on the new tool. One paid step: 100 reader calls plus the warm-up. No push or deployment.

### 2026-11-06 — Alcohol-content review details say why (Fable 5.1)

Audit findings LA-2 and LA-5 (a review kept outside this repo). `parse_alcohol_content` returned None for absent, conflicting, malformed and out-of-range claims alike, so the engine reported the 11-05 headline catch ("80 PROOF" beside "100 PROOF") as "Could not read the alcohol content to check it." `read_alcohol_content` now returns an `AlcoholReading` with the content or the reason, and the finding reads "Could not check the alcohol content: the label states more than one proof (80 proof and 100 proof)."; the absent case keeps its wording, so the evaluation baseline is unchanged. The review note on findings held because OCR read nothing no longer claims "a second reading of the label did not corroborate this"; it says the OCR scan could not read the label. Verdicts unchanged; details only.

Validation: `uv run pytest -q -m "not live"` 379 passed, 3 deselected; ruff clean; the two new engine tests fail with the old wording restored. No paid APIs, push or deployment.

### 2026-11-05 — Ambiguous alcohol-field claims (gpt-6.1-sol)

Reproduced the remaining parser concern through the actual service and real OCR: a generated otherwise-compliant label printed `40% ALC/VOL (80 PROOF) (100 PROOF)`, both readers supplied both proof claims, and all four findings passed because the parser used only the first proof. Parsing now requests review for conflicting readable ABV/proof values, unreadable explicit alcohol-unit/proof markers, signed negative ABV and proof values outside 0–200. Equivalent repetitions and existing `100% DE AGAVE` inputs remain checkable. Peer challenges also cover explicit `100%`/`999%` alcohol claims and OCR-letter substitutions such as `4O% ALC/VOL`. These are bounded patterns rather than an exhaustive OCR grammar. The change covers claims included in the extracted alcohol field; it does not detect statements omitted by both readers or establish exhaustive transcription of the artwork. No paid APIs, push or deployment.

Validation: focused numbers/service/engine suite 72 passed, 2 live tests deselected; full offline suite 369 passed, 3 live tests deselected; offline evaluation 14 scenarios / 56 decisions passed; Ruff and whitespace checks passed. Independent peer challenge (gpt-6.1-terra) agreed after checking malformed explicit claims, duplicate-value positives and agave compatibility.

### 2026-11-05 — Independent audit and safety fixes (gpt-6.1-terra, gpt-6.1-sol)

An independent paired audit found that model `value` and quoted text could disagree while the brand finding passed, fuzzy OCR could overlook changed alcohol numbers, empty OCR could leave a decisive finding, and a recited uppercase warning could pass over a title-case heading. The gate now corroborates both model fields, checks alcohol numbers and units in order, holds assertions for review when supplied OCR is unreadable, and independently checks the heading capitals on the corroborated statement. The intentionally OCR-free engine mode remains available. A match only to a filed fanciful name now requests review of the required brand.

The HTTP upload ceiling now counts streamed bytes even without a valid declared length; oversized or disconnected multipart uploads close partial parser files. One batch per process can upload or run at a time, with its slot retained through cleanup; four other POSTs remain available under smaller body caps. Cancelled batch jobs wait for running worker threads before final cleanup. The batch parser accepts 1,000 images plus the optional CSV. Deeply nested compare JSON is rejected cleanly. Health remains HTTP 200 for liveness but reports degraded when the reader is unconfigured. Limits are per process and assume the documented single-instance deployment. Direct cancellation while Starlette is awaiting its multipart file write remains dependent on upstream cleanup behavior.

The offline gate now includes independent heading-case and numeric-conflict cases: 14 scenarios / 56 decisions. Real OCR regression proof uses the title-case `label_008.png` with a fake reciting reader. Final local suite: 345 passed, 3 skipped; peer-focused suite: 201 passed, 2 live deselected; Ruff, offline gate and package build passed. No paid model calls or deployment. The gate remains fixture agreement, not a production accuracy or legal approval measure.

### 2026-11-05 — Portable review byte limits (gpt-6.1-sol)

Fixed a boundary defect for large imported reports: the web form could download a valid review larger than the verifier's former 8 MiB ceiling. Current four-rule engine reports do not normally approach this boundary. Review serialization and loading now share a 32 MiB encoded-record limit, sufficient for the accepted 5 MiB source plus all permitted notes with UTF-8 or ordinary ASCII JSON escaping. The CLI reads at most that limit plus one byte; export checks its final encoded bytes. Decision text is preserved. URL-encoded form parsing now allows percent-escape overhead while retaining the decoded 5 MiB source limit.

Regression proof imports a near-5-MiB Unicode source with 500 findings, exports maximum-length per-finding and overall notes through HTTP, checks every original finding/note, and runs the real verifier CLI against both UTF-8 and ASCII-escaped records. Oversized CLI input remains rejected. Focused review/evaluation tests: 35 passed; adjacent web/comparison tests: 41 passed; Ruff passed. Existing schema versions, report digests, reviewer identity limitations and stateless operation are unchanged. No push or deployment.

### 2026-11-05 — Preserve review provenance and evaluation failure evidence (gpt-6.1-terra)

Version 2 review records bind the declared app version (or explicit unknown) into the source digest; existing version 1 records retain their original schema and digest validation. Comparisons flag blank rulebook identifiers as unknown; missing identifiers remain invalid imports. Unexpected offline evaluation exceptions replace prior passing artifacts with refusal evidence when the output directory is writable. Added one independent boldness-abstention evidence expectation; evidence assertions remain selective.

# LabelAssay handoff

## Last Updated

### 2026-11-05 — Evidence baseline and comparison provenance (gpt-6-sol)

The offline gate now checks reviewer-facing rule titles and citations against the pinned rulebook, and checks an independent expected detail/text-difference record for one evidence-bearing finding in each scenario. Deliberate citation, title, detail and diff corruption must fail the gate while verdicts stay unchanged. The baseline still does not measure vision accuracy, all report prose, model consistency or legal approval.

Saved-report comparison now carries declared app versions through import. It flags differing labels and missing/older version data separately, and calls a fail-to-pass transition “Now passes in this check” without attributing the cause to corrected artwork. Matching declared versions do not authenticate a build or establish identical OCR/model behavior. The rulebook and verifier logic remain unchanged; no push or deployment.

### 2026-11-04 — Offline evaluation and report-linked human review (gpt-6-astra)

Goal: strengthen reproducible engineering evidence and reviewer handoff without changing the regulatory rulebook. Added a pinned 12-scenario / 48-decision engine baseline, expected/actual matrices, explicit abstention counts, full JSON artifacts and a nondeploying pull-request workflow definition. Added `/review`: upload a completed saved-report row, record per-finding decisions/notes and export a versioned human record with the unchanged normalized report and its SHA-256 digest. Pending decisions remain incomplete; neither completion nor the self-entered reviewer name implies approval/authentication. No model call or persisted review history.

Owners: `evaluation.py` + `tests/fixtures/evaluation/cases.json`; `domain/review.py` owns review schema/hash and `web/review.py` owns stateless routes. Existing engine and rulebook remain unchanged. CLI: `tools/evaluate_offline.py`, `tools/verify_review.py`.

`verify: uv run pytest -q -m "not live"` — **313 passed, 3 live tests deselected**. Ruff and package build pass. Focused review/evaluation tests: 23 passed; mutations reject wrong/missing/duplicate/extra findings and stale versions, while CLI refusal replaces old green artifacts. Baseline: 26 pass, 5 needs_review, 4 fail, 13 not_evaluable, rulebook `d0550ba69224`. This is fixture agreement, not vision accuracy or comprehensive regulatory coverage.

Workbench's combined suite: **54 browser tests passed** across Chromium/Firefox/WebKit. New review scenarios cover invalid uploads, explicit pending/complete records, unchanged automated failures, download validation, no-JavaScript operation, keyboard, 320/640/1280px and WCAG scans. The downloaded browser record passes the real verifier CLI. All 11 combined PDFs (17 pages) pass text/margins and visual inspection. Evidence: `artifacts/evaluation/`, Workbench `artifacts/browser/`, and a run folder kept outside this repo.

No subagents, remote CI run, pushes or deployments. New features remain local; hosted demo unchanged. Reviewer identity/authentication, representative real-artwork evaluation, physical-device and assistive-speech checks remain explicit limitations.

### 2026-11-04 — Local accessibility and report checks (gpt-6-astra)

Goal: complete the accepted compatibility, regression and accessibility follow-up. Added keyboard skip links (including WebKit's explicit tab stop), announced review-filter counts, persistent per-file comparison errors, focused validation messages, reduced-motion progress and compact printed footers/batch introductions. Existing visual style and rulebook are preserved. `tests/browser_server.py` provides real templates/routes with synthetic completed reports and no AI calls; the browser suite lives in Civic Workbench.

Verification: `uv run ruff check .` passed; `uv run pytest -q` **293 passed**, including the three live reader tests. After final CSS changes, focused web/comparison/contrast tests **45 passed**; `uv build` succeeded. Workbench's all-tools suite **42 passed** across Chromium/Firefox/WebKit; this includes six LabelAssay page layouts, keyboard/filter/upload-error behavior and single/batch/comparison exports. PDF text/margin and visual checks passed. Full evidence is in a run folder kept outside this repo.

Remaining: physical iPhone/touch, actual screen-reader speech and native print dialogs are not certified. No subagents, push or deployment. Local existing preview remains at port 8790; the isolated test fixture uses 18790.
