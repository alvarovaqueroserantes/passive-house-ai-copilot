import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // The runtime image ships the TRACED server and nothing else (F5.11).
  //
  // Without it, `infra/web.Dockerfile` had to copy `node_modules` — even after
  // `npm prune --omit=dev`, that is every runtime dependency of every package,
  // whether or not a single line of this app reaches it. Standalone output runs
  // the same trace Next already does for the build and writes
  // `.next/standalone` containing only the files the server actually loads.
  //
  // Measured on this repository, node:22-slim base both times: 263.2 MB -> the
  // number in `infra/web.Dockerfile`'s header.
  //
  // What it changes for the runtime: the entrypoint becomes `node server.js`
  // rather than `next start`, `.next/static` must be copied ALONGSIDE it (the
  // trace deliberately excludes static assets), and the server reads `PORT` and
  // `HOSTNAME` from the environment — `HOSTNAME` must be 0.0.0.0 or it binds
  // localhost and nothing outside the container can reach it.
  output: "standalone",
  // Next 16 writes its own AGENTS.md/CLAUDE.md here, which would shadow the
  // repo's operating doctrine at ../CLAUDE.md.
  agentRules: false,
  // The dev server only trusts `localhost` by default and 403s asset requests that
  // arrive with a 127.0.0.1 Origin, which is the address the backend is bound to.
  allowedDevOrigins: ["127.0.0.1"],
  env: {
    NEXT_PUBLIC_API_BASE: process.env.NEXT_PUBLIC_API_BASE || "http://127.0.0.1:8011",
  },
};

export default nextConfig;
