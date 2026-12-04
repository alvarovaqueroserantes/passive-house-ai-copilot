#!/usr/bin/env bash
# External posture check for the Passive House Copilot deployment. No SSH, no credentials.
#
# WHAT IT IS FOR. Everything this asks can be asked from anywhere on the
# internet, which is the point: it checks the platform the way a monitor, a
# load balancer or a stranger sees it. The one thing it cannot see — whether the
# containers are healthy from the inside — is exactly what `/ready` exists to
# report, so the first assertion is that `/ready` is reachable at all.
#
# WHY IT EXISTS. Run by hand against production on 2026-09-01, before the
# Caddyfile carried its probe block:
#
#     /health      302 -> accounts.google.com     the liveness probe, behind a login
#     /api/health  302 -> accounts.google.com
#     /ready       200  "OK"   <- oauth2-proxy's OWN readiness. 2 bytes, text/plain.
#     /api/ready   200  "OK"   <- the same. The backend was never reached.
#
# So from outside the box there was no way to tell whether Platform was alive, and the
# route `main.ready()` calls "the probe to point a load balancer at" answered 200
# whether the platform was healthy, degraded or gone. A health check that cannot
# fail is not a health check. This script is what would have caught it.
#
#   ./infra/checks/vps_posture.sh https://169.58.239.246.sslip.io
#
# Exit 0 = every assertion held. Exit 1 = at least one did not, and it says which.
set -uo pipefail

HOST="${1:-${PLATFORM_HOST:-}}"
if [ -z "$HOST" ]; then
  echo "usage: $0 https://your.host" >&2
  exit 2
fi
HOST="${HOST%/}"
# Do not disable certificate verification: this is the public posture check, so
# it must reject an expired, self-signed or hostname-mismatched certificate.
CURL=(curl -sS --max-time 15)
fails=0

say()  { printf '%-46s %s\n' "$1" "$2"; }
fail() { say "$1" "FAIL — $2"; fails=$((fails + 1)); }
pass() { say "$1" "ok — $2"; }

code() { "${CURL[@]}" -o /dev/null -w '%{http_code}' "$1"; }
body() { "${CURL[@]}" "$1"; }
ctype() { "${CURL[@]}" -o /dev/null -w '%{content_type}' "$1"; }

echo "== Passive House Copilot posture — $HOST"
echo

# ── 0. WAIT FOR THE BOOT, THEN JUDGE ─────────────────────────────────────────
#
# `docker compose up -d` returns when a container has STARTED, not when it can
# serve. This script used to assert immediately, and the first deploy that
# actually ran it (2026-09-02, after the executable bit was fixed) went red on
#
#     /api/ready reachable    FAIL — HTTP 502
#     /api/health reachable   FAIL — HTTP 502
#
# three seconds after `infra-backend-1 Started`. The assertions were RIGHT and the
# timing was wrong: the backend loads the RAG index and a 1.04 GB reranker, and
# CLAUDE.md measures `/ready` answering ~10 s after start. Production was healthy
# moments later — `{"ready":true,"blocking":[]}`.
#
# A check that fails on every healthy deploy is the same disease as one that
# passes on every broken one: after the second false red nobody reads it. So the
# boot is waited out, with a bound, and the wait is REPORTED — a deploy that took
# 90 s to answer is information, not noise.
#
# 502/000 mean "nothing upstream yet" — Caddy and oauth2-proxy are up and the
# backend has not bound its port. Those are the only two states worth waiting on.
# A 503 is NOT one of them: Platform answers 503 when a BLOCKING degradation is
# present, which is the app SPEAKING, and it is exactly what this script exists
# to report. Waiting it out would turn the one honest failure into a timeout.
READY_TIMEOUT_S="${PLATFORM_POSTURE_READY_TIMEOUT_S:-180}"
waited=0
while :; do
  boot_code=$(code "$HOST/api/ready")
  case "$boot_code" in
    000|502) : ;;       # nothing upstream yet — keep waiting
    *) break ;;         # 200, 503, anything: the app answered. Judge it below.
  esac
  if [ "$waited" -ge "$READY_TIMEOUT_S" ]; then
    say "backend answers at all" \
        "FAIL — still HTTP $boot_code after ${waited}s; it never finished booting"
    fails=$((fails + 1))
    break
  fi
  sleep 3
  waited=$((waited + 3))
done
if [ "$waited" -gt 0 ] && [ "$waited" -lt "$READY_TIMEOUT_S" ]; then
  pass "backend answered after ${waited}s" "boot wait, not a failure"
fi
echo

# ── 1. the readiness probe must be the platform's, not the proxy's ────────────────────
# oauth2-proxy serves its own `/ready` and answers "OK" in plain text. the platform's
# answers JSON and 503 when a BLOCKING degradation is present. Telling them
# apart is the whole check: the wrong one is always green.
r_code=$(code "$HOST/api/ready")
r_body=$(body "$HOST/api/ready")
if [ "$r_code" != "200" ] && [ "$r_code" != "503" ]; then
  fail "/api/ready reachable" "HTTP $r_code (a login redirect means the proxy swallowed it)"
elif [ "$r_body" = "OK" ]; then
  fail "/api/ready is the platform's" "answered the proxy's 2-byte \"OK\" — the backend was never reached"
elif ! printf '%s' "$r_body" | grep -q '"ready"'; then
  fail "/api/ready is the platform's" "body has no \"ready\" key: $(printf '%s' "$r_body" | head -c 90)"
else
  ready=$(printf '%s' "$r_body" | grep -o '"ready":[^,}]*' | head -1)
  pass "/api/ready is the platform's" "HTTP $r_code, $ready"
  if printf '%s' "$r_body" | grep -q '"blocking":\[\]'; then
    pass "no blocking degradation" "blocking: []"
  else
    fail "no blocking degradation" "$(printf '%s' "$r_body" | grep -o '"blocking":\[[^]]*\]')"
  fi
fi

# ── 2. liveness must be readable by a monitor ────────────────────────────────
h_code=$(code "$HOST/api/health")
if [ "$h_code" = "200" ]; then
  pass "/api/health reachable" "HTTP 200"
else
  fail "/api/health reachable" "HTTP $h_code — a monitor cannot see whether the app is up"
fi

# ── 3. the public body must not carry free text ──────────────────────────────
# Every degradation is a fixed slug. The one field that used to interpolate an
# exception message could carry a filesystem path, and these two routes are the
# only unauthenticated ones.
if printf '%s' "$(body "$HOST/api/health")" | grep -qiE '/(srv|home|usr|root)/|Traceback|\\\\'; then
  fail "public body has no server paths" "a path or traceback appears in /api/health"
else
  pass "public body has no server paths" "slugs only"
fi

# ── 4. everything else must still require the login ──────────────────────────
# The probes are the exception, and an exception that grows is how a guard list
# becomes deny-by-enumeration. Assert the shape of the boundary, not just its
# two exits.
guarded_ok=1
for p in /api/conversations /api/ops/turns /api/files/graph-status /api/jobs; do
  c=$(code "$HOST$p")
  case "$c" in
    302|401|403) ;;
    *) fail "guarded: $p" "HTTP $c — expected a login redirect or a refusal"; guarded_ok=0 ;;
  esac
done
[ "$guarded_ok" = 1 ] && pass "everything else needs the login" "4 routes, all refused"

# ── 5. TLS certificate and the front door ───────────────────────────────────
if "${CURL[@]}" -o /dev/null -w '' "$HOST/" ; then
  pass "TLS certificate verifies" "$(printf '%s' "$("${CURL[@]}" -o /dev/null -w '%{http_version} %{ssl_verify_result}' "$HOST/")" )"
else
  fail "TLS certificate verifies" "connection or certificate verification failed"
fi

echo
if [ "$fails" -eq 0 ]; then
  echo "== all assertions held"
else
  echo "== $fails assertion(s) FAILED"
fi
exit $([ "$fails" -eq 0 ] && echo 0 || echo 1)
