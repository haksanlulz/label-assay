# Changelog

## Unreleased, recorded demo

- `demo/replay/` now replays a recorded `gpt-6.2-sol` run (effort `max`, 2026-12-08) instead of the generator's ground truth. All 14 samples give their expected verdict, and every field the model read matches the ground truth. Cost $0.2017 for the 14 labels. Record: `docs/evaluation/demo-gpt-6.2-sol-2026-12-08/`.

## Unreleased, country names in label order

- A country the State Department list writes inverted ("Korea, South", "Bahamas, The", "Gambia, The") is also read in the order a label prints it ("South Korea", "The Bahamas", "Bahamas"). The forms are derived from the list's own entries; "Holland", "Scotland", "England" and "PRC" still go to review.

## Unreleased, wine and malt rules, more fields

- Rules for wine (27 CFR part 4) and malt beverages (part 7) beside the spirits rules, and per-class citations on every rule. The rulebook goes from 4 rules to 21; the table in the README lists each with its citations.
- New checks: alcohol content stated and in an allowed form, the wine range and table-wine limits, malt tenths and the low/reduced-alcohol term, class and type against the application, net contents stated, standard of fill, units, the malt pint/quart/gallon form and the wine U.S. equivalent, the name-and-address statement, its phrase, its city and State, the applicant's name, and an imported product's country of origin.
- Sources: eCFR for 27 CFR parts 4, 5, 7 and 16 and 19 CFR 134.11; NIST Handbook 44 (2026), Appendix C, pages C-6 and C-15 for pints, quarts and gallons and page C-16 for the milliliters in a fluid ounce; 26 U.S.C. 5041(b) for the still-wine tax grades; USPS Publication 28 for State codes.
- The reader now returns the name-and-address statement and the country of origin. Old recordings without them still load.
- Optional application fields `source`, `applicant_name` and `origin`, on the single-label form and as batch CSV columns.
- A rule that does not apply to a label produces no finding, so it no longer counts as "could not be evaluated".
- The bold check no longer fails a heading measured on a line the upright OCR pass read upside down. When the warning only reads after a rotation retry, a not-bold measurement goes to review.
- `tools/make_test_labels.py --demo` builds a 14-label demo set: at least one pass, one fail and one review for each class, among them a title-case warning heading and a one-letter brand variant. `demo/replay/` is rebuilt from it, with ground-truth transcriptions.
- The offline evaluation gate can expect a rule to give no finding (`absent`).
- Rule fixes from a blind review. A net contents the scan did not read, and a "light", "low alcohol" or extra decimal place the scan did not show, are held instead of failed. The other word orders of 7.65(b)(3) ("4.25 percent alcohol by volume") are read. Malt under 0.5% allows tenths or hundredths, not more. A wine range may not straddle 14%, or for still wine the 16%, 21% and 24% tax grades (4.36(c); 26 U.S.C. 5041(b)). Every metric volume and every fluid-ounce figure is checked; centiliters alone fail; wine uses milliliters under a liter and liters from a liter up; the wine U.S. equivalent must be in fluid ounces and, off table 1, is computed (NIST Handbook 44, page C-16). A statement with no readable volume, "1/0 PINT" included, is held; "1/2 L" is no longer read as 2 liters; ".80 L" is read. Bare "OZ" on malt is held. The city-and-State check needs a city, and a State in the bottler's name does not count. "Imported" alone is not the importer phrase. With no origin filed, the country of origin passes only when it names a state on the State Department's "Independent States in the World" list (August 11, 2026; fetched 2026-12-08); "Product of unknown" and other names go to review. `tools/verify_deploy.py` checks wine and malt demo samples against their own citations, and the offline evaluation reports a finding on a rule expected absent instead of crashing.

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
