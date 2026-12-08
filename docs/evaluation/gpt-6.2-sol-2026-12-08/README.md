# GPT-6.2 Sol reader, 100-label scored run, 2026-12-08

The same 100 generated labels as the 2026-11-12 run (`../synthetic-100-2026-11-12/`, seed 20261110; its `manifest.csv` and `applications.csv` apply here unchanged), with the vision reader switched from Claude Haiku 4.5 to `gpt-6.2-sol` at reasoning effort `max`. `ledger.json` has one row per label. `usage.jsonl` has one line per API call, with the token counts the API reported and the cost worked out from them.

| | Total | Passed | Held for review | Failed |
|---|---|---|---|---|
| Compliant | 50 | 35 | 15 | 0 |
| Defective | 50 | 0 | 13 | 37 |

- False passes: 0. False fails: 0. Processing errors: 0.
- Exact match to the manifest's expected verdict: 84 of 100.
- 256 seconds for the batch on the local machine, 6 labels at a time.

## Against the Haiku run

| Reader | False passes | False fails | Held | Cost per label |
|---|---|---|---|---|
| Claude Haiku 4.5 (2026-11-12, commit `6358ad2`) | 0 | 0 | 28 of 100 | not measured; the app's budget estimate is $0.005 |
| GPT-6.2 Sol, effort `max` (this run) | 0 | 0 | 28 of 100 | $0.0131 measured (median $0.0125, range $0.0070 to $0.0311) |

The verdict is the same on all 100 labels, label by label. The rules engine in this run is identical to the one at `6358ad2`.

The same engine fed a perfect reader (the generator's own ground truth; `docs/evaluation/perfect-reader-2026-12-07/before.json`, added with the fewer-reviews change) also gives the same 100 verdicts. Every hold in both runs comes from the scan side (the local OCR's corroboration of the warning), not from what the reader returned. On these labels a stronger reader buys nothing.

The 100 recorded GPT extractions were also replayed, with no API call, through the engine with the fewer-reviews change (commit `b4d9886`) and real OCR: compliant 49 passed / 1 held (`label_088`), defective 38 failed / 12 held, 0 false passes, 0 false fails. That matches the perfect reader on the same engine.

## Cost

Prices used, from OpenAI's pricing page read 2026-12-08: $2.00 per million input tokens, $0.10 per million cached input tokens, $10.00 per million output tokens. Reasoning tokens bill as output. Over the 100 calls: median 678 reasoning tokens per label, at most 2,405.

Total spend for the trial was $1.3767: $1.3059 for this run, $0.0673 for a 5-label cost test before it, and $0.0035 for one warm-up call the app made at start-up. Start-up warm-up now follows the selected reader and can be turned off with `WARM_READER=false`.

## How it was run

- Engine: local `uvicorn` on `127.0.0.1` with `READER=openai`, `OPENAI_MODEL=gpt-6.2-sol`, `OPENAI_EFFORT=max`, `SPEND_CAP_USD` set, `WARM_READER=false`. The key was handed to the process from the OS credential store, never written to a file or the environment of the shell.
- Corpus: `uv run python tools/make_test_labels.py --seed 20261110 --count 100 --out <dir>`.
- Scoring: `uv run python tools/score_batch.py --base-url http://127.0.0.1:<port> --corpus <dir> --out <dir>`.
