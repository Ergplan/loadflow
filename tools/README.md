# Tools

## psse_export.py: .sav to .raw for GridFold AI

GridFold AI reads PSS/E RAW files (versions 32 to 35, and .rawx). It cannot read .sav, which is
PSS/E's own binary format. If you have many .sav files, run this on a Windows PC that has PSS/E:

```
python psse_export.py C:\studies\in C:\studies\out
```

- Use the Python that comes with PSS/E (for PSS/E 35, usually Python 3.9).
- `--psse 33|34|35` is the PSS/E version installed (default 35). `--psse-path` points at the folder
  with psspy if PSS/E is not in the usual place.
- For each `NAME.sav` it writes `NAME.raw` (RAW version 33 by default). A `NAME.snp` next to it is
  written out as `NAME.dyr`; a `NAME.dyr` next to it is copied.
- `--watch` keeps running and converts new or changed files every 30 seconds.
- Results go to `export_log.txt` in the output folder.

This script has not been run here, because PSS/E is licensed software and is not on the build machine.
Try it on one case first and check the log.

## review_openai.py — independent code review

Sends recent changes (or whole files) to an OpenAI model for a second opinion from a different model family, and writes the findings to `docs/reviews/`. Run it on your own computer so the key stays there:

```
export OPENAI_API_KEY=...                  # or a line OPENAI_API_KEY=... in ~/.gridfold/engine.env
python3 tools/review_openai.py             # the last 5 commits
python3 tools/review_openai.py --since 2488927
python3 tools/review_openai.py --files engine/gridfold_engine/faults.py
python3 tools/review_openai.py --dry-run   # what would be sent, no API call
```

`--model` picks the model (default `$OPENAI_REVIEW_MODEL`, else `gpt-5`). Standard library only. Don't paste the key into chat or commit it.

## studio_e2e.py — end-to-end test of the Studio

Drives the Studio in a headless browser: every menu item, typed command and view on the practice grid, the NZ South Island case and an uploaded v35 RAW, then reports page errors, console errors, failed engine requests and ERROR lines in the output window. Screenshots and `report.json` go to `--out`.

```
pip install playwright && playwright install chromium
python3 tools/studio_e2e.py --url http://localhost:5173 --out /tmp/e2e
```
