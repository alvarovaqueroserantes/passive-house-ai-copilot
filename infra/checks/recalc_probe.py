"""Recalculate the reference PHPP workbook and print the exact KPIs.

Run on the host (LibreOffice 26.2.4.2) and inside the container (25.2.3); the
two outputs must agree. If they do not, the image would serve a different exact
number under a `verified` badge — the one failure mode neither a build log nor a
green deploy can reveal.
"""
import json, os, subprocess, sys, time
from pathlib import Path

# Inside the image the app is at /srv/ai-svc; on a host it is this file's
# repository. Derived, never spelled out: the absolute path this used to carry
# named a checkout on one particular laptop and resolved to nothing anywhere
# else — including the machine this probe exists to compare against.
_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, "/srv/ai-svc" if os.path.isdir("/srv/ai-svc")
                   else str(_REPO / "ai-svc"))
from app import phpp_bridge

# `.dockerignore` excludes *.xlsx, so in a container the workbook can only
# arrive as a mount: -v "<dir>:/wb:ro". PLATFORM_PHPP_WORKBOOK_DIR is the same
# override the test suite honours (ai-svc/tests/workbooks.py).
_WORKBOOK_DIR = (os.environ.get("PLATFORM_PHPP_WORKBOOK_DIR") or "").strip()
wb = os.environ.get("PROBE_WB") or str(
    Path("/wb") if os.path.isdir("/wb")
    else Path(_WORKBOOK_DIR) if _WORKBOOK_DIR
    else _REPO / "testdata" / "phpp") + "/PHPP_EN_V10.6_Variants_AKTUELL.xlsx"

print("soffice:", subprocess.run(
    [os.environ.get("PLATFORM_PHPP_SOFFICE_BIN", "soffice"), "--version"],
    capture_output=True, text=True).stdout.strip() or "(sin versión)")
print("workbook:", wb, os.path.getsize(wb), "B")

coords = {k: c for c, k in (phpp_bridge.kpi_names() or {}).items()}   # {nombre: celda}
t = time.time()
outputs = phpp_bridge.read_exact_outputs(wb, coords)
print("recalc s:", round(time.time() - t, 1))
print(json.dumps({k: (round(v, 9) if isinstance(v, float) else v)
                  for k, v in sorted(outputs.items())}, indent=2, sort_keys=True))
