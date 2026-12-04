# Passive House Copilot frontend — Next.js 16.
#
# Build context = repo root:
#   docker build -f infra/web.Dockerfile -t platform-web .
#   docker run -e PLATFORM_API_BASE=https://api.example.com -p 3001:3001 platform-web
#
# What the previous version got wrong, all measured on 2026-08-23: it set
# `NEXT_PUBLIC_API_URL`, a variable no code has ever read (the client reads
# `NEXT_PUBLIC_API_BASE`, web/src/lib/api.ts), at port 8010 which the platform
# left behind — so the built bundle fell through to its default of
# `http://127.0.0.1:8011`, i.e. **every user's browser called their own laptop**.
# It also exposed 3000 while `npm start` listens on 3001, ran `npm ci || npm
# install` (which defeats the lockfile the moment ci fails), and shipped the
# whole dev tree including devDependencies as the runtime image.
#
# The backend URL is a RUNTIME variable, `PLATFORM_API_BASE`, injected per request by
# the root layout (web/src/app/layout.tsx). It is deliberately not
# `NEXT_PUBLIC_API_BASE`: that is inlined by the compiler, so it would freeze one
# environment's backend into the image — and Render's blueprints have no Docker
# build args at all (checked against its spec, 2026-08-23), so it could not even
# be supplied there. One image serves dev and main, and the browser still talks
# to the API directly, with no proxy hop to buffer a 600-second NDJSON stream.
#
# STANDALONE OUTPUT (F5.11). The runtime used to ship `node_modules` — even
# after `npm prune --omit=dev` that is every runtime dependency of every
# package, reached by this app or not. `output: "standalone"` in
# web/next.config.ts runs the same module trace Next already does for the build
# and emits `.next/standalone` holding only the files the server actually loads.
# Measured on this repository, the same node:22-slim base both ways:
#
#     node_modules + .next + `next start`   263.2 MB
#     .next/standalone + .next/static       104.2 MB  (-60.4 %)
#
# Three things follow, and all three are load-bearing: the entrypoint becomes
# `node server.js`; `.next/static` must be copied SEPARATELY, because the trace
# covers what the server IMPORTS and the client's chunks are data it SERVES; and
# `HOSTNAME` must be 0.0.0.0, or the server binds localhost inside the container
# and a published port connects to nothing.

# ── build ───────────────────────────────────────────────────────────────────
FROM node:22-slim AS build
WORKDIR /app

COPY web/package.json web/package-lock.json ./
# `npm ci` exactly: it fails loudly when the lockfile and package.json disagree,
# which is the whole reason a lockfile exists.
RUN npm ci

COPY web/ ./

ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build


# ── runtime ─────────────────────────────────────────────────────────────────
FROM node:22-slim
WORKDIR /app
# `HOSTNAME=0.0.0.0` is not cosmetic: the standalone server binds whatever this
# says and Next's default is localhost, which inside a container means the
# container itself and nothing else.
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3001 \
    HOSTNAME=0.0.0.0

RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 arx

# The traced server: `server.js`, the compiled app, and only the node_modules
# the trace found. No `package.json` and no `next.config.ts` — the
# configuration is compiled into the output and `server.js` is run directly
# rather than through the `next` CLI.
COPY --from=build --chown=arx:arx /app/.next/standalone ./
# SEPARATELY, and on purpose: without this line every page renders and every
# script 404s.
COPY --from=build --chown=arx:arx /app/.next/static ./.next/static
# No `public/` in this project — nothing is served statically from disk, so
# copying it would fail the build on a directory that does not exist.

USER arx
EXPOSE 3001

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS "http://127.0.0.1:${PORT:-3001}/" >/dev/null || exit 1

# `node server.js`, reading PORT from the environment: Render (and any PaaS)
# assigns it, and the hard-coded 3001 in package.json's `start` script — which
# this image no longer runs at all — would ignore it.
CMD ["node", "server.js"]
