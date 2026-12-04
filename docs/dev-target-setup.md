# Provisioning the dev target (P6.1)

Everything here needs a credential or a shell this repository does not have: the
Google console, the repository's own variables, and root on the VPS. It is
written so it can be executed top to bottom without deciding anything.

**What it unblocks.** Playwright out of production, A3.5, A3.7, and the first run
of anything long — today those all share one box with the customers' data.

**What it costs, measured against the numbers in this repository rather than
guessed.** Production peaks at **≈ 4.0 GiB** for one open workbook session (RAG
index 1.8 + compiled graph 1.0 + a LibreOffice recalc 1.1), the two proxies add
**≈ 0.1**, and the dev stack is capped at **2.5 GiB** below — **≈ 6.6 of 7.8
GiB**, leaving ≈ 1.2 GiB. Disk: **+4.5 GB** of images and **+1.3 GB** of volume.

> **Step 0, and it is not optional.** `docs/deployment.md` records 8 GB from a
> spec sheet. Confirm it on the actual machine before anything else:
>
> ```bash
> ssh <user>@169.58.239.246 'free -h; nproc; df -h /'
> ```
>
> If free memory is materially under 1.2 GiB with production running, stop: a dev
> stack that makes the kernel choose a victim is worse than no dev stack.

---

## 1. Google console — one redirect URI

Signed in as the account that owns the existing OAuth client:

1. **APIs & Services → Credentials →** the existing OAuth 2.0 Client ID (the one
   `GOOGLE_CLIENT_ID` in `infra/.env.prod` names).
2. **Authorised redirect URIs → Add URI**:

   ```
   https://dev.169.58.239.246.sslip.io/oauth2/callback
   ```

3. Save.

**The same client, deliberately.** A second client is a second secret to rotate
and a second consent screen to keep in step, for one extra hostname. The plan
says to reuse it.

---

## 2. The host — a second clone, and why it is not the production one

Today `deploy.yml` checks `dev` out **inside the production checkout**, whose
`Caddyfile` and backup script are bind-mounted into running containers. A dev
deploy therefore edits files production is reading.

```bash
ssh <user>@169.58.239.246

sudo git clone  /opt/phcopilot-dev
sudo chown -R "$USER":"$USER" /opt/phcopilot-dev
cd /opt/phcopilot-dev && git checkout -B dev origin/dev

# The licensed reference workbooks are NOT in git. Symlink production's copy
# rather than a second 10 MB of the customer's file on the same disk.
ln -sfn /opt/phcopilot/testdata/phpp /opt/phcopilot-dev/testdata/phpp
```

The deploy key is already on the host and works for both clones — it is an
account credential, not a directory one.

---

## 3. `infra/.env.dev`, mode 600

```bash
cd /opt/phcopilot-dev/infra
cp .env.dev.example .env.dev
chmod 600 .env.dev
```

Then fill it. Every value below is either copied from production or generated
here:

| Variable | Value |
|---|---|
| `DEV_HOST` | `dev.169.58.239.246.sslip.io` |
| `GOOGLE_CLIENT_ID` | the same as production |
| `GOOGLE_CLIENT_SECRET` | the same as production |
| `OAUTH2_COOKIE_SECRET_DEV` | **new**: `openssl rand -base64 32` |
| `PLATFORM_ADMIN_OWNERS` | your address |
| `DEEPSEEK_API_KEY` | the same as production |
| `PROD_NETWORK` | `infra_default` — **confirm with `docker network ls`** |

`.env.dev.example` says `PROD_NETWORK=platform-phpp_default`, which is wrong on this host:
Compose names the network after the *project directory*, and production's is
`infra`. Check it rather than trusting either file:

```bash
docker network ls --format '{{.Name}}' | grep -i default
```

**And one line in production's own file.** Caddy reads `DEV_HOST` from
`.env.prod`, because both sites live in one `Caddyfile`:

```bash
echo 'DEV_HOST=dev.169.58.239.246.sslip.io' | sudo tee -a /opt/phcopilot/infra/.env.prod
cd /opt/phcopilot/infra && docker compose -f docker-compose.prod.yml up -d caddy
```

Until that line exists the dev site block resolves to `dev.invalid` and answers
nothing — which is the safe direction, and is why this is a separate step rather
than a surprise.

---

## 4. Point the deploy workflow at the new clone

`.github/workflows/deploy.yml` currently does `cd /opt/phcopilot && git checkout
dev`. It must become, for the dev job only:

```bash
cd /opt/phcopilot-dev && git fetch --all && git checkout -B dev origin/dev
```

and compose from that path. **This is a repository edit, not a host one** — tell
me when the host side is done and I will make it in a branch, because it is the
step that can break production's deploy if it is made blind.

---

## 5. Turn it on

```bash
gh variable set DEV_TARGET_PROVISIONED --body true --repo alvarovaqueroserantes/phcopilot
```

The workflow reads this and skips the dev job while it is false, so nothing runs
against a half-provisioned host.

---

## 6. Prove it, rather than assume it

```bash
# the site answers, and it is the DEV backend
curl -sf https://dev.169.58.239.246.sslip.io/api/health | head -c 200

# the two stacks are not sharing a database
ssh <user>@169.58.239.246 'docker volume ls | grep -E "app_data|app_uploads"'

# production is unaffected
curl -sf https://169.58.239.246.sslip.io/api/health | head -c 200

# and the memory arithmetic above survived contact
ssh <user>@169.58.239.246 'free -h; docker stats --no-stream --format "{{.Name}} {{.MemUsage}}"'
```

The last one is the step people skip. The 6.6 GiB figure at the top is derived
from measurements taken at different times; the only number that settles it is
`free -h` with both stacks up.

---

## What is still not done after all of this

The posture check against the dev host — `infra/checks/` runs against a URL, and
pointing it at the dev site is a one-line change once the site exists. It is
listed here so it is not mistaken for something this file already did.
