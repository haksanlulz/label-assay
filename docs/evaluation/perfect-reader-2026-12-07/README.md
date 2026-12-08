# Same 100 labels, reader held fixed, 2026-12-07

The 100 generated labels from `synthetic-100-2026-11-12/` (seed 20261110), run through the real check path with the vision reader replaced by the generator's ground truth: `tools/score_perfect_reader.py`. OCR, the second look, the bold check, the rules and the legibility gate are the real ones. No model call was made.

Holding the reader fixed makes every hold here a scan-side or rules-side hold. On `main` this run reproduces the 2026-11-12 paid run exactly (35 compliant passed, 15 held; 37 defective failed, 13 held), so all 15 compliant holds in that run came from the scan side, not from the model.

| | compliant pass | compliant held | compliant fail | defective pass | defective held | defective fail |
|---|---|---|---|---|---|---|
| `main` (`before.json`) | 35 | 15 | 0 | 0 | 13 | 37 |
| this change (`after.json`) | 49 | 1 | 0 | 0 | 12 | 38 |

No false pass and no false fail on either side. The defective label that moved, `label_076` (warning heading in title case), went from held to its expected fail, because the scan now confirms the heading it measures.

Where the 14 compliant holds went:

- 5 bold headings measured 1.26 to 1.30 against a 1.30 bar. The heading/body cut was placed by character count, which lands inside a bold heading; it is now placed at the printed word gap after "WARNING:". Bold headings now measure 1.35 to 1.86, regular ones still 0.69 to 0.80, and the bar is unchanged.
- 3 alcohol statements were read unconfirmed: "Vol.80" (the number pattern refused a number after a period, even one closing an abbreviation) and two strips the full-page scan misread ("8o" for "80"). The second look re-reads that one line.
- 6 warnings were not confirmed word for word: "(l)" or "(I)" read for "(1)", or a whole statement line the detector dropped. The second look re-reads those lines and gaps; the statement must still be in the scan exactly.

The one compliant label still held, `label_088`, has a statement line the gap re-read does not recover; it goes to a person, as before.

This does not measure the vision reader. A paid run through `tools/score_batch.py` measures the whole path.
