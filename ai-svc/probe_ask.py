"""TEMPORARY probe of the live /ask stream: tools, lanes, citations, usage.

Not part of the test suite; delete after the answer-integrity work.
"""
import json
import os
import re
import sys
import time
import urllib.request

FILE_ID = "e66651f1eb4f4d22b0672d54948df83a"
URL = f"http://127.0.0.1:{os.environ.get('PLATFORM_PROBE_PORT', '8011')}/ask"
CITE = re.compile(r"\[([a-z][0-9a-f]{10})\]")


def run(message, file_id=FILE_ID, show_text=True):
    body = {"message": message}
    if file_id:
        body["file_id"] = file_id
    req = urllib.request.Request(URL, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    tools, lanes, text, errs, usage = [], {}, [], [], {}
    ledger, disclaimer = set(), ""
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=900) as resp:
        for raw in resp:
            raw = raw.strip()
            if not raw:
                continue
            try:
                ev = json.loads(raw)
            except json.JSONDecodeError:
                continue
            t = ev.get("type")
            if t == "tool_call":
                tools.append([ev.get("name"), ev.get("args"), ""])
            elif t == "tool_result":
                if tools:
                    tools[-1][2] = "ok" if ev.get("ok") else "ERR"
            elif t == "text":
                text.append(ev.get("text", ""))
            elif t == "error":
                errs.append(ev.get("message"))
            elif t == "done":
                lanes = ev.get("lanes") or {}
                usage = ev.get("usage") or {}
                disclaimer = ev.get("disclaimer") or ""
                ledger = {r.get("ref_id") for r in (ev.get("ledger") or [])}

    answer = "".join(text)
    cited = CITE.findall(answer)
    unresolved = [c for c in cited if c not in ledger]
    print("QUESTION   :", message)
    print("TOOLS      :", [t[0] for t in tools])
    print("LANES      :", lanes)
    print("LEDGER     :", len(ledger), "refs")
    print(f"CITATIONS  : {len(cited)} in answer, {len(set(cited))} distinct, "
          f"{len(unresolved)} UNRESOLVED {unresolved[:5]}")
    cache_pct = (100.0 * usage.get("cached", 0) / usage.get("prompt", 1)
                 if usage.get("prompt") else 0.0)
    print(f"USAGE      : prompt={usage.get('prompt')} "
          f"completion={usage.get('completion')} cached={usage.get('cached')} "
          f"({cache_pct:.0f}% cache-hit)")
    print("USAGE(ALL) :", usage)
    print("DISCLAIMER :", (disclaimer or "(none)")[:70])
    print("ELAPSED    :", f"{time.time() - t0:.1f}s", "| answer", len(answer), "chars")
    if errs:
        print("ERRORS     :", errs)
    if show_text:
        print("ANSWER     :", answer[:6000])
    print("=" * 76)
    sys.stdout.flush()
    return {"lanes": lanes, "cited": len(cited), "unresolved": len(unresolved),
            "usage": usage, "answer": answer}


if __name__ == "__main__":
    for q in sys.argv[1:] or ["What is the specific heating demand?"]:
        run(q)
