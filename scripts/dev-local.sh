#!/usr/bin/env bash
# Bring the whole platform up locally, on the ports this repository actually uses.
#
#   ./scripts/dev-local.sh          start both, wait until they answer, print the URLs
#   ./scripts/dev-local.sh stop     stop them
#   ./scripts/dev-local.sh status   what is listening, and what the backend says
#
# WHY A SCRIPT AND NOT A LINE IN A README. There were three READMEs, and all three
# said `--port 8010`. The platform moved to 8011 and 3001 because an unrelated
# `phpp-dev` checkout squats on 8010/3000 — so following the documentation started
# the backend on the port the OTHER service uses, and the frontend then talked to
# whichever one won the race. One script, one truth.
#
# `--reload-dir app` is load-bearing and not a preference. A bare `--reload`
# watches `.venv` too, and on 2026-08-21 a spurious event on
# `site-packages/openai|httpx` reloaded the worker into a state whose resolver
# failed every DeepSeek call while a fresh process worked.
#
# NEVER edit anything under ai-svc/app/ while a live test is running: the reloader
# fires on every save, and the durable carry was lost to exactly that once.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
API_PORT=8011
WEB_PORT=3001
LOGS="$ROOT/.dev-logs"
mkdir -p "$LOGS"

# The venv layout differs by platform and getting it wrong is a confusing failure.
if   [ -x "$ROOT/ai-svc/.venv/Scripts/python.exe" ]; then PY="$ROOT/ai-svc/.venv/Scripts/python.exe"
elif [ -x "$ROOT/ai-svc/.venv/bin/python" ];        then PY="$ROOT/ai-svc/.venv/bin/python"
else echo "no virtualenv at ai-svc/.venv — create it first" >&2; exit 2; fi

listening() { # $1 = port
  if command -v ss >/dev/null 2>&1; then ss -ltn 2>/dev/null | grep -q ":$1 "
  else netstat -ano 2>/dev/null | grep -qE "[:.]$1 .*LISTEN"; fi
}

status() {
  for p in "$API_PORT" "$WEB_PORT"; do
    if listening "$p"; then echo "  port $p  LISTENING"; else echo "  port $p  down"; fi
  done
  if listening "$API_PORT"; then
    echo "  /health : $(curl -s --max-time 5 "http://127.0.0.1:$API_PORT/health" | head -c 200)"
    echo "  /ready  : $(curl -s --max-time 5 "http://127.0.0.1:$API_PORT/ready" | head -c 200)"
  fi
}

case "${1:-start}" in
  stop)
    # Kill by port rather than by a stored pid: a reloader replaces its worker, so
    # the pid written at start time is routinely not the process to stop.
    # EVERY listener on the port, not the first. `head -1` was a real defect and it
    # cost an hour: two uvicorn processes ended up bound to 8011 at once — Windows
    # permits it under socket reuse — and `curl` reached whichever accepted first.
    # One had the API key loaded and the other did not, so the same request
    # answered correctly or "the provider is not usable" depending on nothing the
    # caller could see. Stopping one of two is worse than stopping none, because
    # it looks like it worked.
    for p in "$API_PORT" "$WEB_PORT"; do
      if command -v ss >/dev/null 2>&1; then
        pids=$(ss -ltnp 2>/dev/null | grep ":$p " | grep -o 'pid=[0-9]*' | cut -d= -f2 | sort -u)
      else
        pids=$(netstat -ano 2>/dev/null | grep -E "[:.]$p .*LISTEN" | awk '{print $NF}' | sort -u)
      fi
      for pid in ${pids:-}; do
        echo "stopping port $p (pid $pid)"
        kill "$pid" 2>/dev/null || taskkill //PID "$pid" //F >/dev/null 2>&1
      done
    done
    # …and the RELOADER'S CHILDREN, which do not own the socket and so are invisible
    # to the loop above. `uvicorn --reload` on Windows spawns its worker through
    # `multiprocessing`; killing the parent leaves that child serving requests on
    # an inherited handle, and Windows keeps attributing the listening socket to
    # the dead parent. Measured: two backends answered on 8011 at once, one with
    # the API key loaded and one without, so the same question succeeded or
    # returned "the provider is not usable" depending on which accepted.
    if command -v powershell >/dev/null 2>&1 || command -v pwsh >/dev/null 2>&1; then
      "${PWSH:-powershell}" -NoProfile -Command "
        Get-CimInstance Win32_Process |
          Where-Object { \$_.Name -match 'python' -and \$_.CommandLine -match 'uvicorn|spawn_main' } |
          ForEach-Object { Stop-Process -Id \$_.ProcessId -Force -ErrorAction SilentlyContinue }"         >/dev/null 2>&1 || true
    else
      pkill -f "uvicorn app.main:app" 2>/dev/null || true
    fi

    sleep 2
    for p in "$API_PORT" "$WEB_PORT"; do
      if listening "$p"; then echo "  WARNING: port $p is STILL held after the stop" >&2; fi
    done
    exit 0 ;;
  status) echo "== local stack"; status; exit 0 ;;
esac

echo "== starting the Passive House Copilot stack locally"

if listening "$API_PORT"; then
  echo "  backend already up on $API_PORT"
else
  echo "  backend  -> http://127.0.0.1:$API_PORT   (log: .dev-logs/api.log)"
  ( cd "$ROOT/ai-svc" && nohup "$PY" -m uvicorn app.main:app \
      --host 127.0.0.1 --port "$API_PORT" --reload --reload-dir app \
      > "$LOGS/api.log" 2>&1 & )
fi

if listening "$WEB_PORT"; then
  echo "  frontend already up on $WEB_PORT"
else
  echo "  frontend -> http://127.0.0.1:$WEB_PORT   (log: .dev-logs/web.log)"
  ( cd "$ROOT/web" && nohup npm run dev > "$LOGS/web.log" 2>&1 & )
fi

# Wait for readiness rather than printing a URL that is not up yet. A cold backend
# loads the encoder and (unless PLATFORM_RAG_RERANK=0) the reranker before it answers.
echo -n "  waiting"
for _ in $(seq 1 90); do
  if listening "$API_PORT" && listening "$WEB_PORT"; then
    if curl -sf --max-time 3 "http://127.0.0.1:$API_PORT/ready" >/dev/null 2>&1; then break; fi
  fi
  echo -n "."; sleep 2
done
echo

status
echo
echo "  open http://127.0.0.1:$WEB_PORT"
echo "  stop with: ./scripts/dev-local.sh stop"
