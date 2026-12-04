#!/usr/bin/env bash
# Put production back on a known-good build, in one command.
#
# WHY THIS EXISTS. Images are tagged by branch, so `docker compose pull` always
# fetches the newest `:main` and the outgoing build becomes dangling — and the
# deploy's own `docker image prune -f` then deletes it. Until 2026-09-07 the
# only documented way back was "revert the commit and push", which rebuilds and
# redeploys: measured at roughly nine minutes with the site still broken for
# all of them.
#
# Two things changed and this script uses both:
#   - the deploy tags the RUNNING images `platform-api:previous` / `platform-web:previous`
#     before pulling, so the last-good build survives the prune locally;
#   - every build is also pushed as `:sha-<commit>`, so anything still in GHCR
#     is addressable by name.
#
# USAGE
#   ./infra/rollback.sh                     # back to the build this box ran before the last deploy
#   ./infra/rollback.sh sha-<full-commit>   # back to a specific build, pulled from GHCR
#   ./infra/rollback.sh --list              # what is available to go back to
#
# WHAT THIS IS NOT. It is not a fix, and the pin it applies is not persistent:
# the next push to `main` deploys `main` again. Roll back to stop the bleeding,
# then revert the commit. The script says so on the way out, every time.
set -euo pipefail

cd "$(dirname "$0")/.."

COMPOSE=(docker compose -f infra/docker-compose.prod.yml --env-file infra/.env.prod)
REGISTRY_BACKEND="ghcr.io/alvarovaqueroserantes/phcopilot/platform-api"
REGISTRY_FRONTEND="ghcr.io/alvarovaqueroserantes/phcopilot/platform-web"

die() { printf '%s\n' "$*" >&2; exit 1; }

[ -f infra/.env.prod ] || die "infra/.env.prod is missing — this must run on the VPS, from /opt/phcopilot."

if [ "${1:-}" = "--list" ]; then
  echo "Local images kept by the last deploy (instant, no pull):"
  docker image ls --format '  {{.Repository}}:{{.Tag}}  {{.CreatedSince}}  {{.ID}}' \
    | grep -E '^\s+platform-(api|web):previous' || echo "  (none — this box has not deployed since the tagging landed)"
  echo
  echo "Currently running:"
  for c in infra-backend-1 infra-frontend-1; do
    printf '  %-20s %s\n' "$c" "$(docker inspect --format '{{index .Config.Image}}' "$c" 2>/dev/null || echo 'not running')"
  done
  echo
  echo "Older builds live in GHCR as :sha-<commit>. List them with:"
  echo "  gh api /orgs/alvarovaqueroserantes/packages/container/phcopilot%2Fplatform-api/versions --jq '.[].metadata.container.tags'"
  exit 0
fi

TARGET="${1:-}"
if [ -z "$TARGET" ]; then
  docker image inspect platform-api:previous >/dev/null 2>&1 \
    || die "no platform-api:previous on this box. Either nothing has deployed since the tagging landed, or the tag was pruned. Pass an explicit build instead: ./infra/rollback.sh sha-<commit>  (see --list)"
  docker image inspect platform-web:previous >/dev/null 2>&1 \
    || die "platform-api:previous exists but platform-web:previous does not. Roll back explicitly: ./infra/rollback.sh sha-<commit>"
  BACKEND_REF="platform-api:previous"
  FRONTEND_REF="platform-web:previous"
  WHAT="the build this box ran before the last deploy"
else
  case "$TARGET" in
    sha-*) : ;;
    *) die "expected a tag of the form sha-<full-commit>, got '$TARGET'. Run --list to see what exists." ;;
  esac
  BACKEND_REF="${REGISTRY_BACKEND}:${TARGET}"
  FRONTEND_REF="${REGISTRY_FRONTEND}:${TARGET}"
  WHAT="$TARGET, pulled from GHCR"
fi

echo "==> rolling production back to ${WHAT}"
echo "    backend:  ${BACKEND_REF}"
echo "    frontend: ${FRONTEND_REF}"
echo

# Keep what is running now, so a rollback of the rollback is also one command.
docker tag "$(docker inspect --format '{{.Image}}' infra-backend-1)" platform-api:rolled-back-from 2>/dev/null || true
docker tag "$(docker inspect --format '{{.Image}}' infra-frontend-1)" platform-web:rolled-back-from 2>/dev/null || true

# `up -d --wait` refuses to return until both containers are healthy, so a
# rollback onto a build that is ALSO broken fails here rather than looking fine.
BACKEND_IMAGE="$BACKEND_REF" FRONTEND_IMAGE="$FRONTEND_REF" \
  "${COMPOSE[@]}" up -d --wait --wait-timeout 300 backend frontend

# The same external check the deploy runs. It is the only thing that knows
# whether /api/ready is the platform's own answer or oauth2-proxy's two-byte "OK".
./infra/checks/vps_posture.sh "https://$(grep -E '^HOST=' infra/.env.prod | cut -d= -f2-)"

cat <<EOF

==> production is back on ${WHAT}.

    THIS PIN IS NOT PERSISTENT. It lives in the environment of the command
    above, not in infra/.env.prod, so:

      - a plain \`docker compose ... up -d\` puts the compose default (:main)
        back, and
      - the next push to \`main\` deploys \`main\` again.

    That is deliberate: a rollback is a way to stop the bleeding, never a way
    to leave production on an unnamed pin nobody remembers. Finish the job:

      1. revert the commit on \`main\` and push, or
      2. fix forward and push,

    and let the pipeline deploy the result. To undo this rollback right now:
    \`./infra/rollback.sh\` will not do it — use
    \`BACKEND_IMAGE=platform-api:rolled-back-from FRONTEND_IMAGE=platform-web:rolled-back-from ${COMPOSE[*]} up -d --wait backend frontend\`.
EOF
