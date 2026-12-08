# Changelog

## Unreleased, second reader

- `READER=openai` reads labels with an OpenAI model (`OPENAI_MODEL`, default `gpt-6.2-sol`; `OPENAI_EFFORT`) through the Responses API with a strict JSON schema. `READER=haiku`, the default, is unchanged. Both readers share one prompt and one schema (`extract/prompt.py`).
- `SPEND_CAP_USD` stops reader calls before the next one could pass the cap, and `USAGE_LOG` writes the token counts and cost of every call, with or without a cap. Each request carries `OPENAI_MAX_OUTPUT_TOKENS` (default 8000), and each call is reserved at that limit plus `OPENAI_MAX_INPUT_TOKENS` (default 8000) at full price, so the cap holds even when calls run at once. One meter serves the whole process.
- Start-up warm-up and `/health` follow the selected reader; `WARM_READER=false` turns the warm-up off.
- `docs/evaluation/gpt-6.2-sol-2026-12-08/`: the 100-label run with `gpt-6.2-sol` at effort `max`. Same verdict as the Haiku run on all 100 labels, 0 false passes, 0 false fails, $0.0131 a label.

## Unreleased, replay demo

- Replay mode (`REPLAY_DIR`) for the public demo. A gallery of sample labels replaces the upload form, the OCR and the rules run live on each sample, the reader's transcription is replayed from a pack, every upload route answers 403, and no reader client is ever built.
- `RECORD_DIR` keeps every real reader answer, keyed for a replay pack. `tools/build_replay_pack.py` builds a pack from recorded answers or, labelled as such, from the generator's ground truth.
- `demo/replay/`: nine generated sample labels, one of each kind in the corpus, with ground-truth transcriptions until a recorded run replaces them.

## Unreleased, review flow and CI

- **Review this label** on every result page opens the review form on that report directly; no saving and re-uploading the JSON.
- `/review` reopens a saved review record, after checking its digest, with its reviewer, decisions and notes filled in, so pending decisions can be finished.
- The offline evaluation workflow runs `ruff check`, the whole suite except the live reader tests, and the offline gate, on every pull request and every push to `main`.
- README: the offline gate's counts are 14 cases and 56 decisions; `/compare` and `/review` are deployed, not local only.

## Unreleased, 2026-12-07

- A second look at scan lines the first read left unconfirmed. When the scan located the warning but does not contain it exactly, each statement line that is not a stretch of the statute, and each line-sized gap where the detector dropped a line, is read again as a magnified strip; the read is used only when two magnifications agree, every strip is a stretch of the statute, and the assembled read then contains it exactly. A short field the scan did not corroborate (an alcohol statement read "8o") gets the same second read of its one line. Nothing lowers the bar: a changed letter on the label reads back changed.
- The bold check cuts the heading from the body at the printed word gap after "WARNING:" instead of by character count, which cut inside a bold heading and diluted its measurement. The 1.30 bar is unchanged.
- An alcohol number written straight after an abbreviation's period ("Vol.80") is read as a number.
- `tools/score_perfect_reader.py` scores the generated corpus through the real check path with the reader replaced by ground truth, with no model call. On the 100 labels: compliant held for review 15 to 1, no false pass, no false fail (`docs/evaluation/perfect-reader-2026-12-07/`).

## Unreleased, 2026-11-12

- The OCR engine's thread pool follows the CPUs the container may use (cgroup quota, or the visible cores), not the host's core count. `OCR_THREADS` overrides it; `/health` reports `ocr_threads`.
- The reader no longer writes the warning twice. The second copy was sometimes a summary, which failed the scan cross-check and held a warning whose quote matched.
- `docs/evaluation/synthetic-100-2026-11-12/`: the 100 generated labels re-scored on the current verdict logic.

Not deployed.

## 0.2.0 — prepared locally, 2026-11-04

- Review queue separates corrections, review findings, uncheckable checks and unreadable files.
- Completed reports retain check times, full findings, citations and text differences.
- Printable single-label and batch reports; JSON exports support comparisons between saved revisions.
- Individual results export comparison-ready JSON; standalone HTML reports preserve styling without scripts or uploaded-image previews.
- Revision comparisons show findings that now pass, distinguish removed/uncheckable rules, and flag rulebook, coverage and declared app-version differences or missing version data.
- Includes preceding local extraction, warning and batch-upload correctness fixes.
- Mobile batch results become readable cards while preserving filters; revision metadata stacks on narrow screens and file inputs stay within the form. Printed headers use high-contrast text.
- Keyboard skip links, announced review-filter counts, reduced-motion progress and focused upload errors. An invalid earlier report remains identified when the corrected report is valid. Compact print spacing prevents a footer-only page; the first batch label can share its introduction page.
- `tests/browser_server.py` supplies synthetic completed reports to the local cross-browser regression suite without contacting an AI reader.
- Alcohol-content findings held for review name the reason (more than one value, an unreadable claim, a value out of range) instead of reporting every case as unreadable; a finding held because OCR read nothing says so instead of claiming a second reading.

Rulebook data is unchanged. This candidate has not been deployed or published.

The offline evaluation baseline also checks each finding's rulebook title and citation, plus independently recorded detail and text differences for one evidence-bearing finding per scenario. It still measures synthetic fixture agreement, not vision accuracy or legal approval.
