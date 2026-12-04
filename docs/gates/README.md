# `docs/gates/`

Measurements that are too slow, too licensed, or too single-writer to run in the
merge gate, recorded so the next person compares against a number instead of
against a memory.

A file here is a **baseline**, not documentation. Each one states the command
that regenerates it and the environment it was taken in, so "did this change?"
is a diff rather than an argument.

| File | What it fixes | Regenerate |
|---|---|---|
| [libreoffice-vs-excel.md](libreoffice-vs-excel.md) | How far LibreOffice and Excel agree on the reference workbook, and why the residual is what it is | `docker compose -f infra/gate.compose.yml run --rm gate sh -c 'python scripts/classify_recalc_diffs.py --out /repo/ai-svc/phpp-graph/build'` |

Regenerate deliberately. These runs need the licensed workbooks (`testdata/`,
gitignored) and a LibreOffice slot with nothing else recalculating.
