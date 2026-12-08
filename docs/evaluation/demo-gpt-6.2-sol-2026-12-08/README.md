# GPT-6.2 Sol reader, demo set recording, 2026-12-08

The 14-label demo set (`tools/make_test_labels.py --demo`, seed 20261110), read by `gpt-6.2-sol` at reasoning effort `max`, with `RECORD_DIR` set so each answer was kept. `demo/replay/` is built from these recordings, so the public demo replays real model output instead of the generator's ground truth. A reading is kept exactly as the model returned it.

`ledger.json` has one row per label. `usage.jsonl` has one line per API call, with the token counts the API reported and the cost worked out from them.

## Result

| | |
|---|---|
| Expected verdict | 14 of 14 (4 compliant passed; 6 defective failed, 4 held as built) |
| False passes / false fails | 0 / 0 |
| Fields read against ground truth | 98 of 98 the same text (whitespace aside), 7 fields on each label |
| Cost | $0.2017 for 14 calls, $0.0144 a label (median $0.0141, range $0.0098 to $0.0207) |

Replayed through the demo path (`REPLAY_DIR=demo/replay`, real OCR), all 14 samples give their expected verdict.

## How it was run

- Engine: local `uvicorn` on `127.0.0.1` at rulebook `07e8537edc04`, with `READER=openai`, `OPENAI_MODEL=gpt-6.2-sol`, `OPENAI_EFFORT=max`, `WARM_READER=false`, `RECORD_DIR` and `USAGE_LOG` set, no spend cap. The key was handed to the process from the OS credential store, never written to a file or the shell's environment.
- Scoring: `uv run python tools/score_batch.py --base-url http://127.0.0.1:<port> --corpus <demo dir> --out <dir>`.
- Pack: `uv run python tools/build_replay_pack.py --corpus <demo dir> --out demo/replay --recorded <record dir> --source "a recorded run of the gpt-6.2-sol reader (reasoning effort max) on 2026-12-08"`.
