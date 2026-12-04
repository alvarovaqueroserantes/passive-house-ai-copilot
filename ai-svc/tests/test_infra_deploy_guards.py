"""The defects that took production down on 2026-09-02, as tests.

None of them is Python. All of them live in `infra/`, all were invisible to every
gate this repository has — the fast suite, the container gate, CI — and together
they cost a ~34-minute outage in which the backend and frontend were `Up
(healthy)` the whole time and only the front door was gone.

They are tested from here because this is the only test tree that runs, and a
guard nobody runs is the thing that failed in the first place.

WHY THIS FILE RESOLVES VALUES INSTEAD OF GREPPING FOR PATTERNS. The first version
pattern-matched `${VAR:-}` in the compose source. An adversarial review then
reproduced the entire outage on a NEW variable spelled `${VAR}` — with every test
green. That is the same class of defect as the outage itself: a check that looks
at one spelling of a thing rather than at what the thing DOES. So the guards below
resolve each value the way docker compose does, under both conditions that matter,
and assert on the RESULT.
"""
from __future__ import annotations

import re
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
INFRA = REPO / "infra"
CADDYFILE = INFRA / "Caddyfile"
COMPOSE_PROD = INFRA / "docker-compose.prod.yml"
COMPOSE_DEV = INFRA / "docker-compose.dev.yml"
DEPLOY_WORKFLOW = REPO / ".github" / "workflows" / "deploy.yml"
CI_WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"

#: A compose interpolation: `${NAME}`, `${NAME-d}`, `${NAME:-d}`, `${NAME?e}`,
#: `${NAME:?e}`. The body is captured whole and interpreted by `_resolve`.
_INTERP = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(:?[-?][^}]*)?\}")

#: An environment mapping line in a compose file: `      KEY: <value>`.
#:
#: `[ 	]` AND NOT `\s`, and the difference was a live hole in these guards for
#: as long as they have existed. `\s*` after the colon matches a NEWLINE, so
#: `environment:` followed by its first entry parsed as one match — key
#: `environment`, value `OAUTH2_PROXY_PROVIDER: google` — and the first variable
#: of every block vanished. Measured 2026-09-09 on `docker-compose.prod.yml`:
#: `OAUTH2_PROXY_PROVIDER`, `MB_JETTY_HOST` and `LITESTREAM_BUCKET` were invisible
#: to `_resolved` and therefore to `_stops_the_deploy`, and four comment lines
#: were being read as values — this file's own docstring warns about a check that
#: looks at one spelling of a thing rather than at what the thing does.
_ENV_LINE = re.compile(r"^[ 	]{2,}([A-Za-z_][A-Za-z0-9_]*):[ 	]*(\S.*?)[ 	]*$",
                       re.M)

REQUIRED = object()
"""Sentinel: docker compose refuses to interpolate and the deploy stops."""


@pytest.mark.parametrize("compose,service", [(COMPOSE_PROD, "backend"),
                                              (COMPOSE_DEV, "backend-dev")])
def test_jev_shadow_configuration_reaches_backend(compose: Path, service: str):
    """A valid provider key in a Compose env file must reach the backend.

    Compose env files only interpolate the YAML. They do not become container
    environment variables on their own. A missing mapping kept Jev unavailable
    even with the key and the shadow flag configured on the host.
    """
    expected = {
        "TYPESAFE_API_KEY": ("", "synthetic-key"),
        "PLATFORM_JEV_ENABLED": ("0", "1"),
        "PLATFORM_JEV_MODEL": ("jev-1.13.0", "jev-test-pin"),
        "PLATFORM_JEV_TIMEOUT_S": ("5.0", "7.0"),
        "PLATFORM_JEV_SHADOW_SAMPLE": ("1.0", "0.25"),
    }
    backend = yaml.safe_load(compose.read_text(encoding="utf-8"))["services"][service]
    environment = backend["environment"]
    for name, (default, configured) in expected.items():
        raw = environment[name]
        assert isinstance(raw, str), name
        assert _INTERP.findall(raw) == [(name, f":-{default}")], name
        assert _resolve(f":-{default}", False, "") == default
        assert _resolve(f":-{default}", True, configured) == configured


def _resolve(body: str | None, present: bool, value: str):
    """What docker compose interpolates, for one placeholder.

    The forms, and the distinction the outage turned on:

      ``${V}``     -> the value, or "" when unset. No fallback at all.
      ``${V-d}``   -> `d` only when UNSET. An empty value passes through as "".
      ``${V:-d}``  -> `d` when unset OR empty.        <- the only safe fallback
      ``${V?e}``   -> refuses when unset.
      ``${V:?e}``  -> refuses when unset OR empty.    <- the only safe requirement

    Caddy's own `{$V:default}` behaves like `${V-d}`: it fires on ABSENT only. So
    a compose line that hands it "" defeats it, which is exactly what happened.
    """
    if body is None:
        return value if present else ""
    colon = body[0] == ":"
    op = body[1] if colon else body[0]
    arg = body[2:] if colon else body[1:]
    triggers = (not present) or (colon and value == "")
    if op == "?":
        return REQUIRED if triggers else value
    return arg if triggers else (value if present else "")


def _compose_env(path: Path) -> dict[str, str]:
    """Every `KEY: value` under an `environment:` mapping, as written."""
    out: dict[str, str] = {}
    for key, raw in _ENV_LINE.findall(path.read_text(encoding="utf-8")):
        out.setdefault(key, raw)
    return out


def _resolved(path: Path, var: str, *, present: bool, value: str = ""):
    """Resolve every compose entry whose value interpolates ``var``."""
    results = []
    for key, raw in _compose_env(path).items():
        for name, body in _INTERP.findall(raw):
            if name == var:
                results.append((key, _resolve(body or None, present, value)))
    return results


def _stops_the_deploy(path: Path, var: str, *, present: bool, value: str = "") -> bool:
    """Does compose REFUSE THE WHOLE FILE for this variable in this state?

    One `:?` is enough, and that is not a shortcut — docker compose interpolates
    the entire file before it starts anything, so a single required value that is
    missing aborts every service. `HOST` is declared `:?` on the caddy service and
    ALSO appears as a bare `${HOST}` inside two `OAUTH2_PROXY_REDIRECT_URL`
    values; those bare uses would give `https:///oauth2/callback`, and they never
    get the chance, because the caddy line stops the run first.

    Modelling this per-entry instead of per-file was wrong in the first draft and
    made the guard demand `:?` on interpolations where it does not belong.
    """
    return any(got is REQUIRED
               for _key, got in _resolved(path, var, present=present, value=value))


# ═══════════════════════════════════════════════════════════════════════════
# 1. An empty value is not an absent one — the fifth time, and the first that
#    reached production.
# ═══════════════════════════════════════════════════════════════════════════

def _caddy_site_placeholders() -> dict:
    """Every placeholder used as a SITE ADDRESS, mapped to its default or None.

    A site block is a line whose stripped form ends in `{` and begins with the
    placeholder. That distinction matters: a bare `{$VAR}` used as a directive
    ARGUMENT elsewhere is not fatal when empty, and demanding `:?` for it would be
    a false alarm.
    """
    out: dict = {}
    for line in CADDYFILE.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("#") or not stripped.endswith("{"):
            continue
        head = stripped[:-1].strip()
        m = re.fullmatch(r"\{\$([A-Z_][A-Z0-9_]*)(?::([^}]*))?\}", head)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def test_no_caddy_site_address_can_ever_resolve_empty():
    """THE OUTAGE, as one assertion — and this time on the resolved VALUE.

    `docker-compose.prod.yml` had `DEV_HOST: ${DEV_HOST:-}` while `Caddyfile` had
    `{$DEV_HOST:dev.invalid}`. Compose set the variable to `""`; Caddy's default
    fires only on ABSENT; the site address expanded to nothing; the Caddyfile grew
    a `{` with no key before it, and Caddy refused to start:

        Error: adapting config using caddyfile: server block without any key is
        global configuration, and if used, it must be first

    Caddy is the only thing listening on 443, so production went with it.

    Both conditions are checked because both occur: a fresh box has the variable
    UNSET, and a box whose `.env` carries `NAME=` has it EMPTY. A site address
    must survive either — by resolving to a real string, or by stopping the deploy
    outright. Silence is the one outcome that is fatal.
    """
    sites = _caddy_site_placeholders()
    assert sites, ("no `{$VAR}` site block found in the Caddyfile — if the syntax "
                   "moved, move this guard with it rather than deleting it")

    bad = []
    for var in sites:
        for condition, kwargs in (("unset", {"present": False}),
                                  ("empty", {"present": True, "value": ""})):
            if _stops_the_deploy(COMPOSE_PROD, var, **kwargs):
                continue          # the run aborts; nothing is recreated
            for key, got in _resolved(COMPOSE_PROD, var, **kwargs):
                if got == "":
                    bad.append(f'{key} resolves to "" when {var} is {condition}')
    assert not bad, (
        f"{bad} — Caddy uses these as SITE ADDRESSES, and an empty one becomes a "
        "`{` with no key in front of it. Caddy then refuses to start and the only "
        "listener on 443 is gone, while every other container stays healthy. Use "
        "`${VAR:-something}` to give it a real value, or `${VAR:?why}` to stop the "
        "deploy before anything is recreated. Caddy's own `{$VAR:default}` is NOT "
        "enough: it fires on absent only, and compose hands it an empty string.")


def test_dev_host_falls_back_and_host_is_required():
    """The two site addresses, pinned by BEHAVIOUR rather than by their text.

    A literal substring assertion would go red on a YAML requote of the identical
    value, and green on a different spelling with the identical defect. These
    assert what the container receives.
    """
    for condition, kwargs in (("unset", {"present": False}),
                              ("empty", {"present": True, "value": ""})):
        dev = _resolved(COMPOSE_PROD, "DEV_HOST", **kwargs)
        assert dev, "DEV_HOST is no longer passed to any service"
        for key, got in dev:
            assert got == "dev.invalid", (
                f"{key} gives {got!r} when DEV_HOST is {condition}; the dev site "
                "block must be inert, not empty")

        assert _resolved(COMPOSE_PROD, "HOST", **kwargs), \
            "HOST is no longer passed to any service"
        assert _stops_the_deploy(COMPOSE_PROD, "HOST", **kwargs), (
            f"nothing stops the deploy when HOST is {condition}. There is no "
            "sensible default for a public hostname, so it must be declared "
            "`${HOST:?why}` somewhere — one `:?` aborts the whole file, before "
            "anything is pulled or recreated.")

    # A real value must still pass through both.
    assert all(v == "real.example" for _k, v in
               _resolved(COMPOSE_PROD, "HOST", present=True, value="real.example"))
    assert all(v == "dev.example" for _k, v in
               _resolved(COMPOSE_PROD, "DEV_HOST", present=True, value="dev.example"))


#: Values with no usable fallback: an empty one does not degrade the platform, it
#: breaks it — and the one fallback `OAUTH2_EMAIL_DOMAINS` had, `*`, opened it.
#: Measured against the pinned images, not assumed.
_MUST_BE_REQUIRED = (
    "HOST", "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "OAUTH2_COOKIE_SECRET",
    "OAUTH2_EMAIL_DOMAINS", "DEEPSEEK_API_KEY",
)


@pytest.mark.parametrize("var", _MUST_BE_REQUIRED)
def test_a_value_with_no_usable_fallback_stops_the_deploy(var):
    """`:?` was applied to HOST and to nothing else in the first fix.

    Four more had the identical shape — no default, shipped blank in
    `.env.prod.example`, required — and three of them make oauth2-proxy exit 1,
    which with `restart: unless-stopped` is a restart loop behind a 502.
    `DEEPSEEK_API_KEY` is the quiet one: the platform starts, serves, and cannot
    call the model. `OAUTH2_EMAIL_DOMAINS` (A-01) is the sixth, and came from the
    other side: it HAD a default, `*`, which let any Google account log in.
    Without a value it is a fourth oauth2-proxy exit 1 (measured 2026-09-14 on
    v7.15.4).
    """
    for condition, kwargs in (("unset", {"present": False}),
                              ("empty", {"present": True, "value": ""})):
        assert _resolved(COMPOSE_PROD, var, **kwargs), \
            f"{var} is no longer passed to any service"
        assert _stops_the_deploy(COMPOSE_PROD, var, **kwargs), (
            f"the deploy proceeds with {var} {condition}, handing the container an "
            "empty value. Declare it `${VAR:?why}` on at least one service so the "
            "run stops with a named error instead of starting something that "
            "cannot work.")


def test_the_env_template_never_ships_a_required_key_blank():
    """`NAME=` assigns the empty string. That is the trap, in the file whose only
    job is to be copied — and `.env.prod.example` shipped five of them."""
    lines = (INFRA / ".env.prod.example").read_text(encoding="utf-8").splitlines()
    blank = [ln for ln in lines
             if any(ln.strip() == f"{v}=" for v in _MUST_BE_REQUIRED)]
    assert not blank, (
        f"{blank} are assigned blank in .env.prod.example. Comment them out "
        "instead: an assigned-but-empty value is what `${VAR:?}` exists to catch, "
        "and a template that pre-types the trap is how it gets copied onto a box.")


@pytest.mark.parametrize("compose", [COMPOSE_PROD, COMPOSE_DEV])
def test_web_search_configuration_reaches_the_backend_container(compose):
    """`--env-file` interpolates Compose; it does not pass variables through."""
    for var, value in (("PLATFORM_WEB_SEARCH_PROVIDER", "brave"),
                       ("PLATFORM_WEB_SEARCH_API_KEY_ENV", "BRAVE_SEARCH_API_KEY"),
                       ("BRAVE_SEARCH_API_KEY", "test-key")):
        resolved = _resolved(compose, var, present=True, value=value)
        assert (var, value) in resolved


def test_failed_deploy_has_a_direct_notification_path():
    """A failed deploy or blocked main release must notify an operator."""
    workflow = _deploy_workflow()
    notify = workflow["jobs"]["notify-deploy-failure"]
    assert set(notify["needs"]) == {"release-ci", "build-and-deploy"}
    assert "".join(notify["if"].split()) == (
        "${{always()&&(needs.build-and-deploy.result=='failure'||"
        "(github.ref_name=='main'&&needs.release-ci.result!='success'))}}"
    ), "CI failed/cancelled/skipped on main must not become a silent skipped deploy"
    text = DEPLOY_WORKFLOW.read_text(encoding="utf-8")
    assert "DEPLOY_FAILURE_WEBHOOK_URL" in text
    assert "curl --fail-with-body" in text


def _allow_list_entries() -> list[tuple[Path, str, str]]:
    """(file, service, raw value) for EVERY service, in every compose file under
    infra/, whose environment sets OAUTH2_PROXY_EMAIL_DOMAINS.

    Not `_resolved`: `_compose_env` keeps the first entry per key per file, and
    each file runs two proxies. Measured 2026-09-14: two entries per file, one
    resolved, so the second proxy was never looked at. YAML, per service, in
    either `environment:` form compose accepts.
    """
    import yaml
    out = []
    for path in sorted(INFRA.rglob("*.y*ml")):
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        services = doc.get("services") if isinstance(doc, dict) else None
        for name, service in (services or {}).items():
            env = (service or {}).get("environment") or {}
            if isinstance(env, list):
                env = dict(item.split("=", 1) for item in env if "=" in item)
            if "OAUTH2_PROXY_EMAIL_DOMAINS" in env:
                raw = env["OAUTH2_PROXY_EMAIL_DOMAINS"]
                out.append((path, name, "" if raw is None else str(raw)))
    return out


def _interpolated(raw: str, var: str, *, present: bool, value: str = ""):
    """The whole string compose hands the container, with ``var`` in one state and
    every other variable unset — or REQUIRED if any placeholder refuses."""
    out, pos = [], 0
    for m in _INTERP.finditer(raw):
        mine = m.group(1) == var
        got = _resolve(m.group(2), present and mine, value if mine else "")
        if got is REQUIRED:
            return REQUIRED
        out += [raw[pos:m.start()], got]
        pos = m.end()
    return "".join(out) + raw[pos:]


#: A dotenv assignment, including the commented-out `#NAME=value` form the
#: templates ship a required key in (`_DECLARATION`'s rule), but not prose,
#: which puts a space after the `#`.
_EMAIL_DOMAINS_ASSIGNMENT = re.compile(
    r"^[ \t]*#?(?:export[ \t]+)?OAUTH2_EMAIL_DOMAINS[ \t]*=(.*)$", re.M)


def test_no_login_can_default_to_every_google_account():
    """A-01: any Google account could log in to production, by default.

    Both proxies read `${OAUTH2_EMAIL_DOMAINS:-*}`, `.env.prod.example` shipped
    `OAUTH2_EMAIL_DOMAINS=*`, and a `*` entry sets `allowAll` in oauth2-proxy
    (v7.15.4 `validator.go:80-100`). Nothing was misconfigured; the default WAS
    the configuration.

    `_MUST_BE_REQUIRED` already refuses an unset or empty value in the production
    file. Three things it cannot see are checked here: the dev file, which
    terminates the same Google login; the second proxy in each file; and a
    template that ships `*`, which is not blank and so passes the blank check.
    """
    entries = _allow_list_entries()
    assert entries, (
        "no compose file under infra/ sets OAUTH2_PROXY_EMAIL_DOMAINS. Either the "
        "login moved and this guard must follow it, or the lookup stopped "
        "matching — and a guard that matches nothing passes forever.")
    assert COMPOSE_PROD in {path for path, _service, _raw in entries}, (
        "docker-compose.prod.yml no longer sets OAUTH2_PROXY_EMAIL_DOMAINS, so "
        "this guard is not looking at the login production runs. (Without a value "
        "the proxy exits 1 — measured 2026-09-14.)")

    opened = []
    for path, service, raw in entries:
        for condition, kwargs in (("unset", {"present": False}),
                                  ("empty", {"present": True, "value": ""})):
            got = _interpolated(raw, "OAUTH2_EMAIL_DOMAINS", **kwargs)
            if got is not REQUIRED:
                opened.append(f"{path.name}: {service} gets {got!r} when "
                              f"OAUTH2_EMAIL_DOMAINS is {condition}")
        got = _interpolated(raw, "OAUTH2_EMAIL_DOMAINS", present=True, value="example.com")
        if got != "example.com":
            opened.append(f"{path.name}: {service} gets {got!r} when the operator "
                          "sets OAUTH2_EMAIL_DOMAINS=example.com")
    assert not opened, (
        f"{opened}. Who may log in is the operator's decision, never a default: "
        "declare it `${OAUTH2_EMAIL_DOMAINS:?why}` on every proxy, so compose "
        "stops before anything is recreated. `*` admits every Google account, "
        "and any other default decides for the operator.")

    examples = sorted(INFRA.glob(".env*.example"))
    assert examples, "no infra/.env*.example found — this guard must move"
    shipped = []
    for example in examples:
        for m in _EMAIL_DOMAINS_ASSIGNMENT.finditer(example.read_text(encoding="utf-8")):
            value = m.group(1).split(" #", 1)[0].strip().strip("'\"")
            # `*` alone or as one entry of a list. Whether the proxy splits an env
            # value on commas was not measured; refusing both readings costs nothing.
            if "*" in {entry.strip() for entry in value.split(",")}:
                shipped.append(f"{example.name}: {m.group(0).strip()}")
    assert not shipped, (
        f"{shipped} — a template is what gets copied onto a box, so this is the "
        "login a new deployment starts with. Ship the key commented out with a "
        "real domain, e.g. `#OAUTH2_EMAIL_DOMAINS=example.com`.")


# ═══════════════════════════════════════════════════════════════════════════
# 2. A check that cannot run is not a check.
# ═══════════════════════════════════════════════════════════════════════════

def _tracked_shell_scripts():
    result = subprocess.run(["git", "ls-files", "-s", "--", "infra"],
                            cwd=REPO, capture_output=True, text=True, check=False)
    if result.returncode:
        detail = (result.stderr or result.stdout or "no Git diagnostic was emitted").strip()
        raise AssertionError(
            "could not inspect tracked infra script modes with `git ls-files -s -- infra` "
            f"(exit {result.returncode}): {detail}")
    out = result.stdout
    rows = []
    for line in out.splitlines():
        if line.rstrip().endswith(".sh"):
            rows.append((line.split(" ", 1)[0], line.split("\t", 1)[1]))
    return rows


def test_tracked_shell_script_lookup_reports_git_stderr(monkeypatch):
    failure = subprocess.CompletedProcess(
        args=["git", "ls-files", "-s", "--", "infra"],
        returncode=128,
        stdout="",
        stderr="fatal: not a git repository",
    )
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: failure)

    with pytest.raises(AssertionError) as caught:
        _tracked_shell_scripts()

    assert "exit 128" in str(caught.value)
    assert "fatal: not a git repository" in str(caught.value)


def test_every_infra_script_is_executable_in_git():
    """`infra/checks/vps_posture.sh` was committed 100644.

    The deploy runs it as `./infra/checks/vps_posture.sh`, so it died with
    `Permission denied` and exit 126 — AFTER `docker compose up -d`. The deploy
    went red, which is right, but for a trivial reason, while the real one — the
    site is down — went unreported. Its own docstring says "a health check that
    cannot fail is not a health check. This script is what would have caught it."
    It could not run either time.

    Git carries the mode; a Windows working tree does not. `git update-index
    --chmod=+x` is how it is set, and nothing but this test would notice it
    slipping back.
    """
    scripts = _tracked_shell_scripts()
    assert scripts, "no tracked shell scripts under infra/ — move this guard"
    bad = [f"{path} (mode {mode})" for mode, path in scripts
           if not int(mode, 8) & stat.S_IXUSR]
    assert not bad, (
        f"tracked shell scripts without the executable bit: {bad}. The deploy "
        "invokes them as `./path/to/script.sh`, which fails with exit 126 — a "
        "failure that looks like a broken script and hides whatever the script "
        "was there to find. Fix with `git update-index --chmod=+x <path>`.")


def test_every_deploy_step_that_recreates_containers_verifies_the_result():
    """Ordering is the whole value of the posture check.

    The first version of this test skipped silently when a hard-coded step name
    was absent, and again when a step had no posture call — so renaming a step, or
    dropping the check from the production step alone, left it asserting nothing
    while staying green. That is the shape this file exists to end, committed in
    the file that ends it.

    It now enumerates steps structurally: anything that runs `up -d` must run the
    posture check afterwards, whatever the step is called.
    """
    wf = (REPO / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    steps = re.split(r"^      - name: ", wf, flags=re.M)[1:]
    assert steps, "deploy.yml has no named steps — the parse is wrong, not the file"

    deploying = [s for s in steps if "up -d" in s]
    assert deploying, "no deploy step runs `docker compose ... up -d` any more"
    for step in deploying:
        name = step.splitlines()[0].strip()
        assert "vps_posture.sh" in step, (
            f"step {name!r} recreates containers and never verifies the result. "
            "That is how a dead front door reports success.")
        assert step.index("up -d") < step.index("vps_posture.sh"), (
            f"step {name!r} runs the posture check BEFORE `up -d`, so it would "
            "verify the release being replaced.")


@pytest.mark.parametrize("path", ["infra/Caddyfile", "infra/docker-compose.prod.yml",
                                  "infra/checks/vps_posture.sh"])
def test_the_files_the_deploy_depends_on_are_where_it_looks(path):
    """A rename that misses the workflow is the same outage by another route."""
    assert (REPO / path).is_file(), f"{path} is gone; the deploy still expects it"


def test_this_module_carries_no_control_characters():
    """Written because it happened here, twice, while this file was being made.

    A backreference is also a valid octal escape, and a doubled backslash passing
    through a shell heredoc collapsed it to the byte 0x01. The regex still
    compiled, still ran, and matched nothing — a guard written to catch a
    production outage would have passed for ever while checking a pattern that
    cannot occur.

    The same shape is already recorded for `app/workbook_writer.py`, where an
    escape became a backspace. Twice is a pattern; this is the assertion that
    ends it.
    """
    raw = Path(__file__).read_bytes()
    bad = [(i, hex(c)) for i, c in enumerate(raw)
           if c < 9 or 11 <= c <= 12 or 14 <= c < 32]
    assert not bad, (
        f"control characters in this module at {bad[:5]}. A regex containing one "
        "compiles and matches nothing — the failure mode this file exists to "
        "prevent, committed in the file that prevents it.")


# ═══════════════════════════════════════════════════════════════════════════
# 3. A check that judges before the thing has booted is a false alarm, and a
#    false alarm is read exactly as often as a false green: never, after twice.
# ═══════════════════════════════════════════════════════════════════════════

POSTURE = INFRA / "checks" / "vps_posture.sh"


def test_the_posture_check_rejects_an_invalid_tls_certificate():
    """The public check must verify the certificate, not just complete a handshake.

    `curl -k` accepts an expired, self-signed or hostname-mismatched certificate;
    that would make the deploy green while browsers reject the site. The live
    deploy runs this check against the public hostname, where the normal CA store
    is available.
    """
    src = POSTURE.read_text(encoding="utf-8")
    command = re.search(r"^CURL=\(([^)]*)\)$", src, re.MULTILINE)
    assert command, "the posture check no longer exposes its curl policy"
    args = command.group(1).split()
    assert "curl" in args, f"the posture probe is not using curl: {args}"
    assert not any(arg in {"-k", "--insecure"} for arg in args), (
        f"the public posture probe disables certificate verification: {args}")
    assert 'pass "TLS certificate verifies"' in src, (
        "the success message must say what the check actually verifies")


def test_the_posture_check_waits_for_the_backend_before_judging_it():
    """The first deploy that actually RAN this script went red on a healthy box.

    `docker compose up -d` returns when a container has STARTED, not when it can
    serve. Measured from the 2026-09-02 deploy log:

        10:05:37  infra-backend-1 Recreated
        10:05:38  infra-backend-1 Started
        10:05:41  /api/ready reachable   FAIL — HTTP 502
                  /api/health reachable  FAIL — HTTP 502

    Three seconds. The backend loads the RAG index and a 1.04 GB reranker, and
    CLAUDE.md measures `/ready` answering ~10 s after start; production returned
    `{"ready":true,"blocking":[]}` moments later. The assertions were right and
    the timing was wrong.

    That matters as much as the missing executable bit did. A check that fails on
    every healthy deploy stops being read, and then the one real failure is
    indistinguishable from the noise — which is how the outage went unreported in
    the first place.
    """
    src = POSTURE.read_text(encoding="utf-8")
    assert "READY_TIMEOUT_S" in src, (
        "the posture check no longer waits for the backend to answer. It runs "
        "seconds after `up -d`, which returns on START, not on ready — so it "
        "will fail on every healthy deploy.")
    assert "sleep" in src, "the wait has no sleep; that is a busy loop, not a wait"

    # The wait must be BOUNDED. A check that hangs is a deploy that hangs.
    assert re.search(r"READY_TIMEOUT_S.*:-\s*\d+", src), (
        "the readiness wait has no default timeout — an unbootable backend would "
        "hang the deploy instead of failing it")

    # And it must not wait out a 503. Platform answers 503 when a BLOCKING degradation
    # is present: that is the app SPEAKING, and the one failure this script exists
    # to report. Waiting it out would turn it into a timeout.
    #
    # THE CASE PATTERNS, NOT THE BLOCK. The first version of this assertion
    # searched the whole wait block for "503" and matched the COMMENT explaining
    # why 503 is deliberately not waited on — a test failing on the prose that
    # documents the very behaviour it demands. Read the arms.
    wait_block = src[src.index("READY_TIMEOUT_S"):]
    wait_block = wait_block[:wait_block.index("esac")]
    keeps_waiting = [
        line.split(")")[0].strip()
        for line in wait_block.splitlines()
        if ")" in line and ";;" in line and "break" not in line.split(";;")[0]
    ]
    assert keeps_waiting, "the wait loop has no case arm that keeps waiting"
    assert not any("503" in pattern for pattern in keeps_waiting), (
        f"the boot wait treats 503 as 'not up yet' (arms: {keeps_waiting}). Platform "
        "answers 503 for a BLOCKING degradation — the one honest failure here — "
        "and waiting it out converts a clear report into a timeout.")


def test_the_wait_comes_before_the_first_assertion():
    """Order, not presence. A wait after the assertions is decoration."""
    src = POSTURE.read_text(encoding="utf-8")
    assert src.index("READY_TIMEOUT_S") < src.index('r_code=$(code "$HOST/api/ready")'), (
        "the readiness wait runs AFTER the first assertion, so the assertion "
        "still races the boot")


# ── THE DEV DEPLOY IS OPT-IN, AND THE SKIP MUST NOT BE SILENT ────────────────
#
# The `Deploy dev` step ran on every push to `dev` and failed on every push to
# `dev`: 4 runs, 4 failures, never once green, always at the same `.env.dev`
# guard, because the VPS has no dev environment. The refusal was correct. Calling
# it a failed build was not — no commit can fix a file missing from a server, so
# the red carried no information about the commit that triggered it.
#
# It is now gated on the repository variable DEV_TARGET_PROVISIONED. The danger
# that introduces is the opposite one: a gate that skips SILENTLY is a false
# green, and this file exists because false greens and false reds are the same
# disease. So the property under test is not "the step is gated" — it is that in
# EVERY state, exactly one of {deploy, say why not} happens.


def _deploy_workflow() -> dict:
    import yaml

    return yaml.safe_load(
        (REPO / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8"))


def _assert_main_release_barrier(deploy: dict, ci: dict) -> None:
    """Check executable workflow structure, never a comment containing a promise."""
    # YAML 1.1 parses the unquoted GitHub `on` key as the boolean True.
    triggers = ci.get("on", ci.get(True, {}))
    assert {"push", "pull_request", "workflow_dispatch", "workflow_call"} <= set(triggers), (
        "CI must retain dev/PR/manual triggers and accept the main deploy call")
    assert triggers["push"]["branches"] == ["dev"], (
        "the standalone push CI lane must still cover dev")
    image_steps = ci["jobs"]["image"]["steps"]
    image_builds = [s for s in image_steps
                    if "docker/build-push-action@" in str(s.get("uses", ""))]
    assert {s["with"].get("target") for s in image_builds} == {"base", "gate"}, (
        "CI must build the production base image and the canonical gate image")
    for step in image_builds:
        assert step["with"].get("push") is False
        tag = step["with"]["tags"]
        assert any(tag in str(s.get("run", "")) and "platform-image-startup.py" in str(s.get("run", ""))
                   for s in image_steps), f"CI does not smoke the {step['with']['target']} image"
    ci_group = ci["concurrency"]["group"]
    deploy_group = deploy["concurrency"]["group"]
    assert "${{ github.ref }}" in ci_group, (
        "CI runs for different refs must not cancel one another")
    for branch in ("main", "dev"):
        called = (ci_group.replace("${{ github.workflow }}", "deploy")
                 .replace("${{ github.ref }}", f"refs/heads/{branch}"))
        caller = deploy_group.replace("${{ github.ref_name }}", branch)
        assert called != caller, (
            "reusable CI shares its caller's github.workflow; a matching "
            "concurrency group would cancel the deployment that called CI")

    jobs = deploy["jobs"]
    call = jobs.get("release-ci", {})
    assert call.get("uses") == "./.github/workflows/ci.yml", (
        "main must call the same CI workflow before publication")
    assert call.get("if") == "github.ref_name == 'main'", (
        "the reusable CI call must run on every main push")
    assert not call.get("with"), (
        "the reusable CI call must not override the pushed event SHA")

    build = jobs["build-and-deploy"]
    needs = build.get("needs", [])
    if isinstance(needs, str):
        needs = [needs]
    assert "release-ci" in needs, (
        "build-and-deploy must depend on the same-event CI result")
    condition = "".join(str(build.get("if", "")).split())
    assert condition == (
        "${{!cancelled()&&(github.ref_name=='dev'||"
        "needs.release-ci.result=='success')}}"
    ), "main requires CI success; cancelled workflows must never publish images"

    # Reusable workflows inherit the caller event's github.sha. Both checkouts
    # must use the default event ref; an explicit ref would defeat that contract.
    for name, workflow in (("CI", ci), ("deploy", deploy)):
        for job in workflow["jobs"].values():
            for step in job.get("steps", []):
                if "actions/checkout@" in str(step.get("uses", "")):
                    assert "ref" not in step.get("with", {}), (
                        f"{name} checkout overrides the event SHA")

    build_steps = build["steps"]
    assert any("actions/checkout@" in str(s.get("uses", ""))
               for s in build_steps), "deployment must check out the event SHA"
    published = {s.get("name"): s for s in build_steps
                 if "docker/build-push-action@" in str(s.get("uses", ""))}
    assert set(published) == {"Build and push backend", "Build and push frontend"}
    assert published["Build and push backend"].get("id") == "backend_image"
    assert published["Build and push frontend"].get("id") == "frontend_image"
    assert published["Build and push backend"]["with"].get("target") == "base", (
        "production must publish the runtime base stage, not the gate stage")
    for step in build_steps:
        if "docker/build-push-action@" in str(step.get("uses", "")):
            assert step.get("with", {}).get("push") is True
            assert "sha-${{ github.sha }}" in step.get("with", {}).get("tags", ""), (
                "published images need a SHA-labelled rollback tag")

    digest_check = next(s for s in build_steps
                        if s.get("name") == "Published image digests are pullable")
    assert digest_check["env"] == {
        "BACKEND_DIGEST": "${{ steps.backend_image.outputs.digest }}",
        "FRONTEND_DIGEST": "${{ steps.frontend_image.outputs.digest }}",
    }, "inspect the digest outputs of this run's two pushed images"
    assert "imagetools inspect \"${BACKEND_IMAGE}@${BACKEND_DIGEST}\"" in digest_check["run"]
    assert "imagetools inspect \"${FRONTEND_IMAGE}@${FRONTEND_DIGEST}\"" in digest_check["run"]
    assert build_steps.index(digest_check) > max(build_steps.index(s) for s in published.values())

    prod = next(s for s in build_steps if s.get("name") == "Deploy production")
    lines = [line.strip() for line in prod["with"]["script"].splitlines()
             if line.strip() and not line.lstrip().startswith("#")]
    commands = "\n".join(lines)
    required = [
        "DEPLOY_SHA=${{ github.sha }}",
        "git fetch origin main",
        'test "$(git rev-parse origin/main)" = "$DEPLOY_SHA"',
        'git merge --ff-only "$DEPLOY_SHA"',
        'test "$(git rev-parse HEAD)" = "$DEPLOY_SHA"',
        "git diff --quiet HEAD --",
        "BACKEND_DIGEST=${{ steps.backend_image.outputs.digest }}",
        "FRONTEND_DIGEST=${{ steps.frontend_image.outputs.digest }}",
        'export BACKEND_IMAGE="ghcr.io/alvarovaqueroserantes/phcopilot/platform-api@$BACKEND_DIGEST"',
        'export FRONTEND_IMAGE="ghcr.io/alvarovaqueroserantes/phcopilot/platform-web@$FRONTEND_DIGEST"',
    ]
    for command in required:
        assert command in lines, f"production is missing exact-SHA command: {command}"
    assert [commands.index(c) for c in required] == sorted(commands.index(c) for c in required), (
        "pin the checkout and images to github.sha before any compose pull")
    assert commands.index(required[-1]) < commands.index("docker compose -f infra/docker-compose.prod.yml --env-file infra/.env.prod pull"), (
        "tracked-tree check and both digest pins must precede production pull")
    smoke = commands.index('/usr/local/bin/platform-image-startup.py')
    second_fetch = commands.rfind("git fetch origin main")
    stop = commands.index("docker compose -f infra/docker-compose.prod.yml --env-file infra/.env.prod stop backend")
    assert smoke < second_fetch < commands.rfind(required[2]) < stop, (
        "recheck origin/main after image smoke and before stopping backend")

    dev = next(s for s in build_steps if s.get("name") == "Deploy dev")
    dev_lines = [line.strip() for line in dev["with"]["script"].splitlines()
                 if line.strip() and not line.lstrip().startswith("#")]
    dev_commands = "\n".join(dev_lines)
    dev_required = [
        'test "$(git -C /opt/phcopilot-dev rev-parse origin/dev)" = "$DEPLOY_SHA"',
        'git -C /opt/phcopilot-dev checkout -B dev "$DEPLOY_SHA"',
        'test "$(git -C /opt/phcopilot-dev rev-parse HEAD)" = "$DEPLOY_SHA"',
        "git -C /opt/phcopilot-dev diff --quiet HEAD --",
        "BACKEND_DIGEST=${{ steps.backend_image.outputs.digest }}",
        "FRONTEND_DIGEST=${{ steps.frontend_image.outputs.digest }}",
        'export BACKEND_IMAGE_DEV="ghcr.io/alvarovaqueroserantes/phcopilot/platform-api@$BACKEND_DIGEST"',
        'export FRONTEND_IMAGE_DEV="ghcr.io/alvarovaqueroserantes/phcopilot/platform-web@$FRONTEND_DIGEST"',
    ]
    for command in dev_required:
        assert command in dev_lines, f"dev is missing exact-image command: {command}"
    assert "git fetch origin dev" in dev_lines
    assert 'test "$(git rev-parse origin/dev)" = "$DEPLOY_SHA"' in dev_lines
    assert [dev_commands.index(c) for c in dev_required] == sorted(
        dev_commands.index(c) for c in dev_required), (
        "dev must validate its tracked tree and pin images before compose")
    assert dev_commands.index(dev_required[-1]) < dev_commands.index(
        "docker compose -f infra/docker-compose.dev.yml --env-file infra/.env.dev config >/dev/null")
    assert dev_commands.index('git -C /opt/phcopilot-dev fetch origin dev') < dev_commands.index(dev_required[0]), (
        "dev must fetch then reject an obsolete event SHA")
    assert (dev_commands.index('git fetch origin dev') <
            dev_commands.index('test "$(git rev-parse origin/dev)" = "$DEPLOY_SHA"') <
            dev_commands.index('docker compose -f infra/docker-compose.dev.yml --env-file infra/.env.dev pull')), (
        "dev must recheck the remote branch before image replacement")


def _eval_release_job_if(expr: str, *, branch: str, ci: str, build: str,
                         workflow_cancelled: bool = False) -> bool:
    """Evaluate only the small, known GitHub expression subset in these jobs."""
    import ast

    source = expr.strip()
    if source.startswith("${{") and source.endswith("}}"):
        source = source[3:-2].strip()
    for token, value in (("always()", "True"),
                         ("cancelled()", str(workflow_cancelled)),
                         ("github.ref_name", repr(branch)),
                         ("needs.release-ci.result", repr(ci)),
                         ("needs.build-and-deploy.result", repr(build)),
                         ("&&", "and"), ("||", "or")):
        source = source.replace(token, value)
    source = re.sub(r"!(?!=)", "not ", source)
    tree = ast.parse(source, mode="eval")
    allowed = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.Compare,
               ast.Eq, ast.NotEq, ast.Constant, ast.UnaryOp, ast.Not)
    assert all(isinstance(node, allowed) for node in ast.walk(tree)), (
        f"the release guard cannot evaluate this expression: {expr}")
    return bool(eval(compile(tree, "<release-condition>", "eval"),  # noqa: S307
                     {"__builtins__": {}}, {}))


def test_main_reuses_same_sha_ci_before_any_release_step():
    _assert_main_release_barrier(
        _deploy_workflow(), yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8")))


@pytest.mark.parametrize("branch,ci,build,cancelled,expected_build,expected_notify", [
    ("dev", "skipped", "success", False, True, False),
    ("dev", "skipped", "failure", False, True, True),
    ("main", "success", "success", False, True, False),
    ("main", "failure", "skipped", False, False, True),
    ("main", "cancelled", "skipped", False, False, True),
    ("main", "skipped", "skipped", False, False, True),
    ("main", "success", "skipped", True, False, False),
    ("dev", "skipped", "skipped", True, False, False),
])
def test_release_job_conditions_are_fail_closed(branch, ci, build, cancelled,
                                                expected_build, expected_notify):
    jobs = _deploy_workflow()["jobs"]
    assert _eval_release_job_if(jobs["release-ci"]["if"], branch=branch,
                                ci=ci, build=build,
                                workflow_cancelled=cancelled) is (branch == "main")
    assert _eval_release_job_if(jobs["build-and-deploy"]["if"], branch=branch,
                                ci=ci, build=build,
                                workflow_cancelled=cancelled) is expected_build
    assert _eval_release_job_if(jobs["notify-deploy-failure"]["if"], branch=branch,
                                ci=ci, build=build,
                                workflow_cancelled=cancelled) is expected_notify


def test_release_barrier_guard_rejects_invariant_breaks():
    """Deliberately break each release edge and prove the guard goes red."""
    import copy

    deploy = _deploy_workflow()
    ci = yaml.safe_load(CI_WORKFLOW.read_text(encoding="utf-8"))
    missing_dependency = copy.deepcopy(deploy)
    missing_dependency["jobs"]["build-and-deploy"].pop("needs")
    with pytest.raises(AssertionError, match="depend on the same-event CI"):
        _assert_main_release_barrier(missing_dependency, ci)

    wrong_sha = copy.deepcopy(deploy)
    prod = next(s for s in wrong_sha["jobs"]["build-and-deploy"]["steps"]
                if s.get("name") == "Deploy production")
    prod["with"]["script"] = prod["with"]["script"].replace(
        "git merge --ff-only \"$DEPLOY_SHA\"", "git pull origin main")
    with pytest.raises(AssertionError, match="exact-SHA command"):
        _assert_main_release_barrier(wrong_sha, ci)

    cancelled_can_publish = copy.deepcopy(deploy)
    cancelled_can_publish["jobs"]["build-and-deploy"]["if"] = (
        cancelled_can_publish["jobs"]["build-and-deploy"]["if"]
        .replace("!cancelled()", "always()"))
    with pytest.raises(AssertionError, match="cancelled workflows"):
        _assert_main_release_barrier(cancelled_can_publish, ci)

    dirty_tree = copy.deepcopy(deploy)
    prod = next(s for s in dirty_tree["jobs"]["build-and-deploy"]["steps"]
                if s.get("name") == "Deploy production")
    prod["with"]["script"] = prod["with"]["script"].replace(
        "git diff --quiet HEAD --", "true", 1)
    with pytest.raises(AssertionError, match="exact-SHA command"):
        _assert_main_release_barrier(dirty_tree, ci)

    mutable_image = copy.deepcopy(deploy)
    prod = next(s for s in mutable_image["jobs"]["build-and-deploy"]["steps"]
                if s.get("name") == "Deploy production")
    prod["with"]["script"] = prod["with"]["script"].replace(
        "platform-api@$BACKEND_DIGEST", "platform-api:sha-$DEPLOY_SHA")
    with pytest.raises(AssertionError, match="exact-SHA command"):
        _assert_main_release_barrier(mutable_image, ci)

    stale_run = copy.deepcopy(deploy)
    prod = next(s for s in stale_run["jobs"]["build-and-deploy"]["steps"]
                if s.get("name") == "Deploy production")
    prod["with"]["script"] = prod["with"]["script"].replace(
        'test "$(git rev-parse origin/main)" = "$DEPLOY_SHA"', "true")
    with pytest.raises(AssertionError, match="exact-SHA command"):
        _assert_main_release_barrier(stale_run, ci)

    wrong_stage = copy.deepcopy(deploy)
    backend = next(s for s in wrong_stage["jobs"]["build-and-deploy"]["steps"]
                   if s.get("name") == "Build and push backend")
    backend["with"]["target"] = "gate"
    with pytest.raises(AssertionError, match="runtime base stage"):
        _assert_main_release_barrier(wrong_stage, ci)

    no_runtime_smoke = copy.deepcopy(ci)
    for step in no_runtime_smoke["jobs"]["image"]["steps"]:
        if step.get("with", {}).get("target") == "base":
            step["with"]["target"] = "gate"
    with pytest.raises(AssertionError, match="production base image"):
        _assert_main_release_barrier(deploy, no_runtime_smoke)

    dirty_dev = copy.deepcopy(deploy)
    dev = next(s for s in dirty_dev["jobs"]["build-and-deploy"]["steps"]
               if s.get("name") == "Deploy dev")
    dev["with"]["script"] = dev["with"]["script"].replace(
        "git -C /opt/phcopilot-dev diff --quiet HEAD --", "true")
    with pytest.raises(AssertionError, match="dev is missing exact-image command"):
        _assert_main_release_barrier(dirty_dev, ci)

    mutable_dev_image = copy.deepcopy(deploy)
    dev = next(s for s in mutable_dev_image["jobs"]["build-and-deploy"]["steps"]
               if s.get("name") == "Deploy dev")
    dev["with"]["script"] = dev["with"]["script"].replace(
        "platform-api@$BACKEND_DIGEST", "platform-api:sha-$DEPLOY_SHA")
    with pytest.raises(AssertionError, match="dev is missing exact-image command"):
        _assert_main_release_barrier(mutable_dev_image, ci)


def _eval_if(expr: str, *, ref_name: str, provisioned: str) -> bool:
    """Evaluate a GitHub `if:` expression under one state.

    Deliberately narrow: it understands the operators these conditions actually
    use and REFUSES anything else. A translator that silently mis-reads an
    expression it was never taught would answer confidently and wrongly, which is
    the failure mode every other guard in this file was written against.
    """
    py = expr.replace("&&", "and").replace("||", "or").replace("!=", "__NE__")
    py = py.replace("github.ref_name", repr(ref_name))
    py = py.replace("vars.DEV_TARGET_PROVISIONED", repr(provisioned))
    py = py.replace("__NE__", "!=")
    leftover = re.findall(r"\b(?:github|vars|env|secrets|inputs)\.[\w.]+", py)
    assert not leftover, (
        f"this guard cannot evaluate {expr!r} — it does not understand "
        f"{leftover}. Teach it, or the condition goes untested.")
    assert not re.search(r"[a-zA-Z_]+\s*\(", py), (
        f"this guard cannot evaluate the function call in {expr!r}")
    return bool(eval(py, {"__builtins__": {}}, {}))  # noqa: S307 — vetted above


def test_exactly_one_dev_step_runs_in_every_state():
    """Deploy, or say why not. Never both, and never neither."""
    steps = _deploy_workflow()["jobs"]["build-and-deploy"]["steps"]
    dev_steps = [s for s in steps
                 if "dev" in str(s.get("if", "")) and "ref_name" in str(s.get("if", ""))]
    assert len(dev_steps) == 2, (
        f"expected a deploy step and a skip notice, found {len(dev_steps)}: "
        f"{[s.get('name') for s in dev_steps]}")

    # GitHub renders an unset repository variable as the empty string, so "unset"
    # is a real state and not a hypothetical.
    for provisioned in ("true", "false", "", "TRUE", "1", "yes"):
        live = [s["name"] for s in dev_steps
                if _eval_if(s["if"], ref_name="dev", provisioned=provisioned)]
        assert len(live) == 1, (
            f"with DEV_TARGET_PROVISIONED={provisioned!r}, {len(live)} dev steps "
            f"run ({live}). Two is a contradiction; zero is a SILENT skip, which "
            "reads on the run page as though nothing was wrong.")

    # And none of it may fire on a push to main.
    for s in dev_steps:
        assert not _eval_if(s["if"], ref_name="main", provisioned="true"), (
            f"step {s['name']!r} also runs on a push to main")


def test_the_skip_is_written_where_a_person_will_look():
    """A skipped step renders grey in the Actions UI, which reads as 'fine'."""
    steps = _deploy_workflow()["jobs"]["build-and-deploy"]["steps"]
    notice = [s for s in steps
              if "DEV_TARGET_PROVISIONED !=" in str(s.get("if", ""))]
    assert len(notice) == 1, "the skip notice is gone"
    body = notice[0].get("run", "")
    assert "GITHUB_STEP_SUMMARY" in body, (
        "the skip notice only prints to the log. The run summary is the one "
        "place a person actually reads; a skip nobody sees is a false green.")
    assert "DEV_TARGET_PROVISIONED" in body and ".env.dev" in body, (
        "the notice does not say how to bring the target online, so it reports a "
        "state without an exit from it.")


def test_a_dev_push_still_builds_and_pushes_the_images():
    """The gate covers the deploy, never the part that tests the commit."""
    steps = _deploy_workflow()["jobs"]["build-and-deploy"]["steps"]
    builds = [s for s in steps if "build-push-action" in str(s.get("uses", ""))]
    assert len(builds) == 2, f"expected 2 image builds, found {len(builds)}"
    for s in builds:
        cond = str(s.get("if", ""))
        assert "DEV_TARGET_PROVISIONED" not in cond, (
            f"build step {s['name']!r} is gated on the dev deploy variable. Then "
            "a dev push would verify nothing at all.")


def test_the_env_dev_refusal_survives_the_gate():
    """Opt-in must not mean opt-out of the check.

    The moment the operator sets the variable, a box with no `.env.dev` — or a
    dev site that comes up broken — has to go red again. If the gate replaced the
    guard rather than fronting it, this whole change would have traded a useless
    red for a dangerous green.
    """
    steps = _deploy_workflow()["jobs"]["build-and-deploy"]["steps"]
    dev = [s for s in steps if s.get("name") == "Deploy dev"]
    assert dev, "the Deploy dev step is gone entirely"
    script = dev[0]["with"]["script"]
    assert "infra/.env.dev" in script and "exit 1" in script, (
        "the .env.dev refusal was removed along with the gate")
    assert "vps_posture.sh" in script, (
        "the dev deploy no longer verifies what it deployed")


def test_production_is_never_opt_in():
    """Whatever is done to dev, the main path stays unconditional."""
    steps = _deploy_workflow()["jobs"]["build-and-deploy"]["steps"]
    prod = [s for s in steps if s.get("name") == "Deploy production"]
    assert prod, "the production deploy step is gone"
    assert prod[0]["if"].strip() == "github.ref_name == 'main'", (
        f"the production deploy grew a condition: {prod[0]['if']!r}. A deploy to "
        "main that can be silently switched off is how a release stops shipping "
        "while every check stays green.")


# ── the credential the container could not read ──────────────────────────────
#
# MEASURED IN PRODUCTION 2026-09-07. The off-site backup was wired exactly as
# `infra/.env.prod.example` and `docs/deployment.md` instructed — `scp` the rclone
# config to `infra/secrets/`, then `chmod 600` — and the first push failed:
#
#   "Failed to load config file \"/srv/secrets/rclone.conf\":
#    open /srv/secrets/rclone.conf: permission denied"
#
# surfaced on /api/health as `backup_offsite_failing: exit 1`, which names neither
# the file nor the cause. `scp` lands the file owned by root, `chmod 600` means
# owner-only, and the image runs as uid 10001. Both documents were internally
# consistent and both were wrong in the same way, so agreeing with each other
# proved nothing — which is why the guard below reads the uid out of the
# Dockerfile rather than trusting either of them, in the spirit of this module's
# header: check what the thing DOES.


def _container_uid() -> int:
    """The uid the backend actually runs as, from the image that defines it."""
    text = (INFRA / "ai-svc.Dockerfile").read_text(encoding="utf-8")
    user = re.search(r"^USER\s+(\S+)", text, re.M)
    assert user, "infra/ai-svc.Dockerfile no longer sets USER — it runs as root"
    name = user.group(1)
    if name.isdigit():
        return int(name)
    made = re.search(rf"useradd[^\n]*--uid\s+(\d+)\s+{re.escape(name)}\b", text)
    assert made, f"USER is {name!r} but no `useradd --uid <n> {name}` creates it"
    return int(made.group(1))


def _runbooks_that_chmod_the_rclone_config() -> list[Path]:
    """Every tracked file that tells an operator to chmod that credential."""
    found = []
    for path in _tracked_text_files():
        try:
            body = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if re.search(r"chmod\s+[0-7]{3,4}[^\n]*secrets/rclone\.conf", body):
            found.append(path)
    return found


def _tracked_text_files() -> list[Path]:
    out = subprocess.run(
        ["git", "ls-files", "--", "docs", "infra", "README.md"],
        cwd=REPO, capture_output=True, text=True, check=True).stdout
    return [REPO / line for line in out.splitlines() if line.strip()]


def test_every_runbook_gives_the_rclone_config_to_the_container_user():
    """A runbook that says `chmod` must also say `chown`, to the real uid.

    Not "mentions chown somewhere": the uid has to be the one the image runs as.
    Renumber the user in the Dockerfile and this fails, which is the point — the
    two documents cannot drift from the image behind their backs.
    """
    uid = _container_uid()
    runbooks = _runbooks_that_chmod_the_rclone_config()
    assert runbooks, (
        "no runbook documents placing infra/secrets/rclone.conf any more. If the "
        "off-site backup setup moved, move this guard with it rather than "
        "deleting it — it exists because the instructions were wrong for months.")

    missing = []
    for path in runbooks:
        body = path.read_text(encoding="utf-8", errors="replace")
        if not re.search(rf"chown\s+{uid}(:{uid})?\b[^\n]*", body):
            missing.append(path.relative_to(REPO).as_posix())
    assert not missing, (
        f"these tell the operator to chmod the rclone config but never to chown "
        f"it to uid {uid}, the user the backend runs as: {missing}. The file "
        f"arrives owned by root, 600 makes it owner-only, and the container reads "
        f"`permission denied` — reported as `backup_offsite_failing: exit 1`.")


def test_the_runbook_proves_the_remote_before_production_depends_on_it():
    """Every runbook must tell the operator to exercise the remote by hand first.

    NOT because `sync` needs the folder to exist — measured 2026-09-07, it
    creates a missing destination itself, and an earlier version of this test
    claimed otherwise on a hypothesis that turned out to be wrong. The reason is
    that `rclone mkdir && rclone lsd` fails ON THE OPERATOR'S TERMINAL, with
    rclone's own message, while `backup_offsite_failing: exit 1` on a health
    probe names neither the file nor the cause.

    `docs/deployment.md` has always had the step and `infra/.env.prod.example`
    did not, so which document an operator happened to read decided whether a
    broken token was found in a second or in a week.
    """
    missing = []
    for path in _runbooks_that_chmod_the_rclone_config():
        body = path.read_text(encoding="utf-8", errors="replace")
        if "rclone mkdir" not in body:
            missing.append(path.relative_to(REPO).as_posix())
    assert not missing, (
        f"these document the off-site setup without ever creating the remote "
        f"folder: {missing}. Add `rclone mkdir <remote>` before the first sync.")


# ═══════════════════════════════════════════════════════════════════════════
# 5. The front door's version is a security floor, not a preference.
# ═══════════════════════════════════════════════════════════════════════════

#: The first oauth2-proxy release that normalises header names, and therefore the
#: first that refuses an underscore variant of a filtered header. Below it,
#: CVE-2025-64484 (High, 8.5) lets an authenticated user send
#: `X_Forwarded_Email: someone-else@example.com`, which FastAPI — named in the
#: advisory alongside Django and Flask — normalises straight onto the header
#: `identity.py` derives every owner from. Raise this constant when a later
#: advisory raises it; never lower it.
_OAUTH2_PROXY_FLOOR = (7, 13, 0)

#: `image: quay.io/oauth2-proxy/oauth2-proxy:vMAJOR.MINOR.PATCH`
_OAUTH2_PROXY_IMAGE = re.compile(
    r"^\s*image:\s*\S*oauth2-proxy/oauth2-proxy:v(\d+)\.(\d+)\.(\d+)\s*$", re.M)


def _oauth2_proxy_pins() -> list[tuple[Path, tuple[int, int, int]]]:
    """Every pinned oauth2-proxy version in every compose file that ships one."""
    pins = []
    for path in sorted(INFRA.glob("docker-compose.*.yml")):
        text = path.read_text(encoding="utf-8", errors="replace")
        for major, minor, patch in _OAUTH2_PROXY_IMAGE.findall(text):
            pins.append((path, (int(major), int(minor), int(patch))))
    return pins


def test_the_oauth_proxy_is_pinned_above_the_header_smuggling_fix():
    """The identity boundary cannot run on a version that leaks identity.

    Platform has no login of its own: `ai-svc/app/identity.py` reads the caller out of
    a header the proxy injects, and `OwnerGate` in `ai-svc/app/main.py` denies by
    default on the strength of it. That makes the proxy's version part of the
    tenant model, not part of the plumbing.

    This test exists because the pin does not look dangerous. It sat at v7.9.0
    for the life of the deployment while two advisories landed above it, and
    nothing in the repository — not CI, not the container gate, not the posture
    check — could have said so. A version floor is the only guard that reads a
    number nobody looks at.

    It asserts the floor over EVERY compose file that ships the image, because
    the dev stack terminates the same Google login with the same cookie secret:
    an unpatched proxy beside production is an unpatched proxy.
    """
    pins = _oauth2_proxy_pins()
    assert pins, (
        "no oauth2-proxy image pin found under infra/. Either the front door "
        "moved and this guard must follow it, or the regex stopped matching — "
        "and a guard that matches nothing passes forever.")

    floor = ".".join(str(n) for n in _OAUTH2_PROXY_FLOOR)
    stale = [f"{path.name} pins v{'.'.join(str(n) for n in version)}"
             for path, version in pins if version < _OAUTH2_PROXY_FLOOR]
    assert not stale, (
        f"oauth2-proxy must be pinned at v{floor} or later: {stale}. Below "
        f"v{floor} an authenticated user can smuggle `X_Forwarded_Email` past "
        "the proxy's header filter (CVE-2025-64484), and FastAPI normalises it "
        "onto the header Platform derives every owner from.")


def test_both_proxies_run_the_same_version():
    """One login covers both upstreams, so one version must cover both proxies.

    The two instances share a cookie secret and a Google client; a session minted
    by one is accepted by the other. Patching only the API-side proxy would leave
    the web-side one issuing sessions under the older code, which is the same
    exposure wearing a different container name.
    """
    versions = {version for _, version in _oauth2_proxy_pins()}
    assert len(versions) <= 1, (
        f"oauth2-proxy is pinned at more than one version: "
        f"{sorted('v' + '.'.join(str(n) for n in v) for v in versions)}. Both "
        "instances terminate the same login with the same cookie secret; they "
        "are one trust boundary and must be one version.")


# ═══════════════════════════════════════════════════════════════════════════
# 6. A deploy you cannot undo is a deploy you cannot make safely.
# ═══════════════════════════════════════════════════════════════════════════

ROLLBACK = INFRA / "rollback.sh"


def _deploy_steps() -> list[dict]:
    return _deploy_workflow()["jobs"]["build-and-deploy"]["steps"]


def test_one_deploy_runs_at_a_time_and_is_never_cancelled_midway():
    """Two merges a minute apart used to run two SSH scripts on one box.

    They interleave `git pull`, `compose pull` and `up -d`, and the state that
    comes out — a checkout on one commit, containers on another — reports
    success from both runs. `cancel-in-progress` is the half that is easy to get
    wrong: cancelling a deploy inside `up -d` leaves containers half-replaced,
    so the correct value here is false and a future edit that flips it to true
    for speed is trading an outage for a few seconds.
    """
    wf = _deploy_workflow()
    concurrency = wf.get("concurrency")
    assert concurrency, (
        "deploy.yml declares no `concurrency` group, so two pushes deploy at "
        "once. Add one keyed on the branch.")
    group = str(concurrency.get("group", ""))
    assert "ref_name" in group or "ref" in group, (
        f"the concurrency group {group!r} is not per-branch, so a dev push "
        "would queue behind a production deploy.")
    assert concurrency.get("cancel-in-progress") is False, (
        "cancel-in-progress must be explicitly false: cancelling a run inside "
        "`docker compose up -d` leaves production half-replaced.")


def test_every_pushed_image_carries_an_immutable_tag():
    """`:main` is mutable by design, which is why it cannot be a way back.

    After `pull`, the previous build is dangling and the deploy's own
    `docker image prune -f` deletes it. Without a second, immutable tag the only
    addressable history is whatever GHCR still holds by digest — and a digest
    nobody wrote down is not a rollback plan.
    """
    build_steps = [s for s in _deploy_steps()
                   if "build-push-action" in str(s.get("uses", ""))]
    assert build_steps, "no image is built here any more — this guard must move"

    for step in build_steps:
        name = step.get("name", "<unnamed>")
        tags = [t.strip() for t in str(step["with"]["tags"]).splitlines() if t.strip()]
        assert any("sha-" in t for t in tags), (
            f"step {name!r} pushes {tags}, none of which is immutable. Add a "
            "`:sha-${{ github.sha }}` tag — it costs one manifest and it is what "
            "infra/rollback.sh reaches for when the local :previous tag is gone.")
        assert any("ref_name" in t for t in tags), (
            f"step {name!r} no longer pushes a branch tag, so the compose "
            f"default would pull nothing: {tags}")


def test_the_deploy_names_the_running_images_before_it_replaces_them():
    """The prune is what removed the way back, so the tag must precede the pull.

    `docker tag <running image id> platform-api:previous` is the entire mechanism:
    a tagged image is not dangling, so `docker image prune -f` leaves it alone.
    Order is the whole point — tagging after the pull names the NEW image, which
    would make `rollback.sh` a very slow no-op.
    """
    # Selected by CONDITION, not by script contents. The dev step also names
    # docker-compose.prod.yml — it re-applies the prod compose to pick up
    # Caddy's dev site block — so a content filter catches it too, and dev is
    # deliberately not rolled back: it is the disposable one.
    prod = [s for s in _deploy_steps()
            if "up -d" in str(s.get("with", {}).get("script", ""))
            and s.get("if") is not None
            and _eval_if(str(s["if"]), ref_name="main", provisioned="false")]
    assert prod, "no production deploy step found — this guard must move"

    for step in prod:
        script = step["with"]["script"]
        name = step.get("name", "<unnamed>")
        assert "platform-api:previous" in script and "platform-web:previous" in script, (
            f"step {name!r} replaces the containers without naming what they "
            "were running. `docker image prune -f` then deletes it and there is "
            "nothing local to roll back to.")
        # The first version of this compared against `script.index("pull")`,
        # which matched `git pull origin main` on line three and failed a
        # correctly ordered script. The pull that matters is the compose one:
        # it is what makes the outgoing image dangling. Measuring the adjacent
        # thing instead of the thing is the defect this whole file exists for.
        image_pull = re.search(r"^\s*docker compose .*\bpull\b.*$", script, re.M)
        assert image_pull, (
            f"step {name!r} no longer runs `docker compose ... pull`, so this "
            "guard cannot tell whether the :previous tag precedes it.")
        assert script.index("platform-api:previous") < image_pull.start(), (
            f"step {name!r} tags :previous AFTER `docker compose pull`, so the "
            "tag names the incoming build, not the outgoing one.")
        assert "--wait" in script, (
            f"step {name!r} does not wait for health, so a container that never "
            "starts is reported by the posture check as a site-wide failure "
            "instead of by compose as the one service that is wrong.")


def test_the_rollback_script_exists_and_verifies_what_it_did():
    """A rollback that does not check itself is a second outage.

    `--wait` is what makes rolling back onto a build that is ALSO broken fail
    loudly, and the posture check is the only thing that knows whether
    `/api/ready` is the platform's answer or oauth2-proxy's two-byte "OK".
    """
    assert ROLLBACK.is_file(), (
        "the rollback script is gone from infra/. The deployment runbook and "
        "the deploy's :previous tagging both assume it exists.")
    body = ROLLBACK.read_text(encoding="utf-8")
    assert "up -d" in body and "vps_posture.sh" in body, (
        "rollback.sh must recreate the containers and then verify them.")
    assert body.index("up -d") < body.index("vps_posture.sh"), (
        "rollback.sh runs the posture check before `up -d`, so it verifies the "
        "release it is replacing.")
    # NOT `"--wait" in body`. That version passed with --wait deleted from the
    # command, because the script's own closing advice quotes an `up -d --wait`
    # line for undoing the rollback. Assert it on the line that RUNS, and
    # ignore anything inside the heredoc, or the guard measures its own prose.
    executable = body.split("cat <<EOF", 1)[0]
    up_lines = [ln for ln in executable.splitlines()
                if "up -d" in ln and not ln.lstrip().startswith("#")]
    assert up_lines, "rollback.sh has no executable `up -d` outside its help text"
    assert all("--wait" in ln for ln in up_lines), (
        f"rollback.sh recreates containers without waiting for health: "
        f"{up_lines}. Rolling back onto another broken build would look like it "
        "worked.")
    assert "NOT PERSISTENT" in body, (
        "rollback.sh must say, on the way out, that the pin does not survive the "
        "next deploy. An operator who believes otherwise leaves production on an "
        "unnamed image until the next push quietly undoes it.")


# ═══════════════════════════════════════════════════════════════════════════
# 7. What a deploy is allowed to interrupt, and what the box is allowed to eat.
# ═══════════════════════════════════════════════════════════════════════════

#: The measured cold graph compile (`phpp_brain.py`). A deploy that interrupts
#: one leaves a `cancelled` job the user must retry, and the retry pays the same
#: 88 seconds. Any grace period below this is a promise the deploy cannot keep.
_COMPILE_SECONDS = 88


def _prod_services() -> dict:
    import yaml
    return yaml.safe_load(COMPOSE_PROD.read_text(encoding="utf-8"))["services"]


def _seconds(value: str) -> int:
    m = re.fullmatch(r"(\d+)(s|m)?", str(value).strip())
    assert m, f"cannot read a duration out of {value!r}"
    return int(m.group(1)) * (60 if m.group(2) == "m" else 1)


def test_a_deploy_gives_a_compile_time_to_finish():
    """Docker's default stop grace is 10 s. The work in flight is 88.

    Every deploy before 2026-09-07 SIGKILLed whatever the backend was doing: a
    graph compile died mid-`soffice` and came back `cancelled` at the next boot,
    a streaming turn ended with no `done` event and therefore no persisted
    ledger. Neither is reported as a deploy failure, because from Docker's side
    nothing failed.

    Two numbers have to agree, and the order matters: uvicorn's own graceful
    timeout must be SHORTER than compose's grace period, so the server finishes
    on its own terms and Docker's kill is only the backstop.
    """
    backend = _prod_services()["backend"]
    grace = backend.get("stop_grace_period")
    assert grace, (
        "the backend declares no stop_grace_period, so Docker kills it 10 s "
        f"into a shutdown — against a measured {_COMPILE_SECONDS} s compile.")
    grace_s = _seconds(grace)
    assert grace_s >= _COMPILE_SECONDS, (
        f"stop_grace_period is {grace_s} s, below the measured "
        f"{_COMPILE_SECONDS} s compile: a deploy still interrupts one.")

    dockerfile = (INFRA / "ai-svc.Dockerfile").read_text(encoding="utf-8")
    m = re.search(r"--timeout-graceful-shutdown\s+(\d+)", dockerfile)
    assert m, (
        "the backend image runs uvicorn with no --timeout-graceful-shutdown, so "
        "it drops connections the moment it is asked to stop and the compose "
        "grace period buys nothing.")
    uvicorn_s = int(m.group(1))
    assert uvicorn_s < grace_s, (
        f"uvicorn waits {uvicorn_s} s but Docker kills at {grace_s} s — the "
        "server must always finish first, or the graceful path never runs.")


def test_the_backend_is_the_one_that_dies_when_memory_runs_out():
    """`settings.py` records OOMKilled=true for this service.

    With no ceiling anywhere the kernel picks among caddy, two oauth2-proxies,
    the frontend and the backend. Killing Caddy takes the only listener on 443
    with it while the process that caused the pressure keeps running — the
    2026-09-02 shape, arrived at by a different route. A limit on the backend
    makes the recoverable container the victim.
    """
    backend = _prod_services()["backend"]
    assert backend.get("mem_limit"), (
        "the backend declares no mem_limit, so an OOM can take the front door "
        "instead of the app that caused it.")
    assert backend.get("memswap_limit") == backend.get("mem_limit"), (
        "memswap_limit must equal mem_limit. Without it the container swaps, "
        "and a multi-GiB process swapping on VPS disk does not recover — it "
        "stops answering while still looking alive to every probe.")


def test_no_container_can_fill_the_disk_with_its_own_logs():
    """json-file ships `max-size: -1`: unbounded, until the disk is.

    The backend is the one that matters — PLATFORM_OTEL_EXPORTER defaults to
    `console`, so every span the tracer would emit lands in this file — but a
    rotation policy covering one service is a policy nobody can rely on.
    """
    missing = [name for name, svc in _prod_services().items()
               if not (svc.get("logging") or {}).get("options", {}).get("max-size")]
    assert not missing, (
        f"these services log without rotation: {missing}. Add `logging:` with "
        "a max-size, or one of them fills the disk and takes the rest with it.")


def test_the_api_refuses_an_oversized_body_at_the_edge():
    """`main.py` reads the whole upload before comparing it to the 10 MiB cap.

    `content = await file.read()` happens first, so a 1 GB POST costs 1 GB of
    the backend's memory — on a container that now has a hard ceiling — before
    anything refuses it. Caddy can answer 413 without the bytes reaching the
    app at all.
    """
    caddyfile = CADDYFILE.read_text(encoding="utf-8")
    api_blocks = caddyfile.count("handle /api/*")
    assert api_blocks, "no /api/* handler in the Caddyfile — this guard must move"
    limits = len(re.findall(r"request_body\s*\{[^}]*max_size", caddyfile, re.S))
    assert limits >= api_blocks, (
        f"{api_blocks} /api/* handler(s) but only {limits} body limit(s). Every "
        "site that proxies uploads needs one, or the app pays the memory for a "
        "request it is going to refuse anyway.")


def test_a_caddyfile_change_is_actually_applied():
    """The Caddyfile is a bind mount, so `up -d` does not pick it up.

    `git pull` rewrites the file on disk, but compose recreates a container only
    when its service DEFINITION changes. A routing change therefore ships,
    deploys green, and does not take effect — with nothing anywhere saying so.
    """
    prod = [s for s in _deploy_steps()
            if "up -d" in str(s.get("with", {}).get("script", ""))
            and s.get("if") is not None
            and _eval_if(str(s["if"]), ref_name="main", provisioned="false")]
    assert prod, "no production deploy step found — this guard must move"
    for step in prod:
        # EXECUTABLE LINES ONLY. The first version of this asserted
        # `"caddy reload" in script` and passed with the command deleted,
        # because the comment above it explains what `caddy reload` does. That
        # is the third time in this branch a guard has matched its own prose;
        # the rule is now explicit: strip comments before asserting on a script.
        lines = [ln for ln in step["with"]["script"].splitlines()
                 if ln.strip() and not ln.lstrip().startswith("#")]
        reload_lines = [ln for ln in lines if "caddy reload" in ln]
        assert reload_lines, (
            f"step {step.get('name')!r} mounts infra/Caddyfile and never reloads "
            "Caddy, so every routing change since the last container recreation "
            "is on disk and not in force.")
        guarded = [ln for ln in lines
                   if "git diff" in ln and "Caddyfile" in ln]
        assert guarded, (
            "the reload is unconditional. It should fire only when the "
            "Caddyfile actually changed, so a normal deploy stays a no-op and "
            "a reload failure means something.")


# ═══════════════════════════════════════════════════════════════════════════
# 8. The two halves of "somebody finds out".
# ═══════════════════════════════════════════════════════════════════════════

def test_the_alerting_variables_reach_the_container():
    """`backup.py` has pinged a heartbeat since it was written. It never ran.

    `notify.configured()` reads the environment INSIDE the container, and the
    production compose passed none of these — so every `ping()` returned
    `not_configured` and every failure mail was skipped, silently, for the life
    of the deployment. The code was right; the wiring did not exist.

    Blank is the correct default here and the guard allows it: `notify.py` tests
    for truthiness, so an empty value means "unconfigured", not a broken SMTP
    dial. What the guard refuses is the variable being ABSENT from the compose
    file, which is the state where an operator can set it in `.env.prod` and
    nothing happens.
    """
    env = _compose_env(COMPOSE_PROD)
    read_by_code = ("PLATFORM_BACKUP_HEARTBEAT_URL", "PLATFORM_SMTP_HOST", "PLATFORM_SMTP_PORT",
                    "PLATFORM_SMTP_USER", "PLATFORM_SMTP_PASSWORD", "PLATFORM_SMTP_FROM",
                    "PLATFORM_NOTIFY_TO")
    missing = [v for v in read_by_code if v not in env]
    assert not missing, (
        f"these are read by app/backup.py and app/notify.py and never reach the "
        f"container: {missing}. Setting one in infra/.env.prod would do nothing, "
        "which is worse than not offering it.")


def test_rclone_is_new_enough_to_warn_about_its_own_deadline():
    """Debian ships 1.60.1 (2022). The warning it needs to print arrived in 1.74.

    Google is retiring the shared OAuth client ID that `rclone config` hands out
    by default — announced 2026-07-06, charging "later in 2026, following 90
    days of notice", the ID disabled before the notice ends. Rclone prints a
    warning from 1.74.0. On 1.60.1 the box is told nothing, and the first
    symptom is `backup_offsite_failing` on a health probe that names neither
    Google nor the deadline.

    The credential fix is an operator step. This is the half that can say so.
    """
    dockerfile = (INFRA / "ai-svc.Dockerfile").read_text(encoding="utf-8")
    lines = [ln for ln in dockerfile.splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    body = "\n".join(lines)

    assert not re.search(r"^\s*rclone\s*\?\s*$", body, re.M), (
        "rclone is being installed from apt again. Debian's 1.60.1 predates the "
        "shared-client-ID retirement warning entirely.")

    m = re.search(r"COPY --from=rclone/rclone:(\d+)\.(\d+)(?:\.(\d+))?\s", body)
    assert m, (
        "no pinned rclone image is copied in. app/backup.py calls push_offsite() "
        "on every successful pass and without a binary there is nowhere for the "
        "copy to go.")
    version = (int(m.group(1)), int(m.group(2)))
    assert version >= (1, 74), (
        f"rclone is pinned at {'.'.join(m.groups(default='0'))}, below the 1.74.0 "
        "that first warns about the shared client ID being retired.")

    assert re.search(r"^\s*RUN\s+rclone version\s*$", body, re.M), (
        "the rclone binary is copied from an alpine image and never run. "
        '"Go ships a static binary" is a claim; running it is the measurement, '
        "and the build is the only place where finding out is cheap.")


# ═══════════════════════════════════════════════════════════════════════════
# 9. The gate's floor of false failures.
# ═══════════════════════════════════════════════════════════════════════════

def test_no_tracked_shell_script_is_crlf_in_the_working_tree():
    """Two of the container gate's three failures were this, and neither was real.

    Git stores LF — `.gitattributes` says `* text=auto eol=lf` — but the gate
    mounts the WORKING TREE, and a script checked out CRLF on Windows is a script
    the container's `/bin/sh` cannot run: it fails on `$'\r'` and the test that
    invoked it reports a broken script. On 2026-09-07 `infra/backup-push.sh` was
    `i/lf w/crlf` and two tests in `test_notify_and_offsite.py` failed for it,
    inside a floor of noise a reader had to diff against a remembered list.

    `git ls-files --eol` is the only thing that can see this: the file's CONTENT
    is identical to what git has, so a diff is clean and `git status` says
    nothing. It reports the index and working-tree endings separately, which is
    exactly the discrepancy.

    Fixing one file is not the fix; a checkout can reintroduce it. `rm <path> &&
    git checkout -- <path>` restores LF, and this is what says which file.
    """
    out = subprocess.run(["git", "ls-files", "--eol", "--", "infra", "scripts"],
                         cwd=REPO, capture_output=True, text=True)
    if out.returncode != 0:
        pytest.skip("git is unavailable; this guard needs `git ls-files --eol`")
    assert out.stdout.strip(), "no tracked files under infra/ — this guard must move"

    crlf = []
    for line in out.stdout.splitlines():
        # `i/lf    w/crlf  attr/text=auto eol=lf   infra/backup-push.sh`
        fields = line.split("\t", 1)
        if len(fields) != 2 or not fields[1].endswith(".sh"):
            continue
        if "w/crlf" in fields[0] or "w/mixed" in fields[0]:
            crlf.append(fields[1])
    assert not crlf, (
        f"these tracked shell scripts are CRLF in the working tree: {crlf}. The "
        "container gate mounts this tree, and /bin/sh cannot run a CRLF script — "
        "it dies on $'\r' and the failure reads as a broken script. Restore each "
        "with `rm <path> && git checkout -- <path>`.")


def test_the_gate_builds_a_stage_that_carries_git():
    """Three guards shelled out to git in an image that has none.

    `test_every_infra_script_is_executable_in_git` and the two `_tracked_text_files()`
    guards raised FileNotFoundError rather than running — so the checks written
    because an executable bit slipped once were themselves not running, in the
    one place that matters. Errors, not skips, inside the same floor of noise.

    Asserted structurally: the compose file must select a build TARGET, and the
    Dockerfile must define that stage and install git in it. A gate that silently
    went back to the runtime image would quietly stop running three guards.
    """
    import yaml
    gate = yaml.safe_load((INFRA / "gate.compose.yml").read_text(encoding="utf-8"))
    build = gate["services"]["gate"]["build"]
    target = build.get("target")
    assert target, (
        "gate.compose.yml no longer selects a build target, so it runs the "
        "runtime image — which has no git, and three guards error instead of "
        "running.")

    dockerfile = (INFRA / build["dockerfile"].split("/")[-1]).read_text(encoding="utf-8")
    stage = re.search(rf"^FROM\s+\S+\s+AS\s+{re.escape(target)}\s*$(.*)",
                      dockerfile, re.M | re.S)
    assert stage, f"the Dockerfile defines no `{target}` stage"

    # INSTALLED, not merely mentioned. The first version asserted `\bgit\b` over
    # the stage and passed with git removed from the apt line, because the stage
    # also runs `git config --system --add safe.directory` and its comment
    # explains `git ls-files` twice. Fifth time in this round that a guard has
    # read its own prose; the rule is: strip comments, then match the command.
    body = "\n".join(ln for ln in stage.group(1).splitlines()
                     if ln.strip() and not ln.lstrip().startswith("#"))
    installs = re.search(r"apt-get\s+install[^\n&]*", body)
    assert installs and re.search(r"(?:^|\s)git(?:\s|\\|$)", installs.group(0)), (
        f"the `{target}` stage does not apt-get install git — it runs "
        f"{installs.group(0) if installs else 'no apt-get install at all'}. Three "
        "guards shell out to `git ls-files` and error without it.")


def test_the_gate_can_write_the_artefact_its_own_tests_read():
    """Four `slow` tests read a gitignored file the gate could not produce.

    `ai-svc/phpp-graph/build/compiled_graph.json.gz` comes from
    `python -m phpp.build`, and `phpp/build.py` writes to `REPO_ROOT / "build"` —
    a fixed constant, no environment variable. With `/repo` mounted read-only the
    build could not run, so on a fresh checkout those four ERRORED and nothing
    said why.

    A bind rather than a tmpfs, deliberately: a tmpfs HIDES an artefact the
    developer's tree already has, so a machine that had paid the ~73 s once would
    pay it on every run.
    """
    import yaml
    gate = yaml.safe_load((INFRA / "gate.compose.yml").read_text(encoding="utf-8"))["services"]["gate"]

    build_mounts = [v for v in gate["volumes"] if "phpp-graph/build" in v]
    assert build_mounts, (
        "nothing mounts ai-svc/phpp-graph/build, so the gate cannot write the "
        "compiled graph four of its own slow tests read.")
    for mount in build_mounts:
        assert not mount.rstrip().endswith(":ro"), (
            f"{mount} is read-only; `python -m phpp.build` cannot write there.")
    assert not gate.get("tmpfs"), (
        "a tmpfs over the build directory hides an artefact the tree may already "
        "have, turning a one-off 73 s cost into a per-run one.")

    command = str(gate["command"])
    assert "phpp.build" in command, (
        "the gate no longer builds the compiled graph when it is missing, so a "
        "fresh checkout goes back to four errors with no explanation.")


def _gate_script_tokens() -> list[str]:
    """The gate's `sh -c` script as shell tokens, with `;`, `&&`, `(` … split out."""
    import shlex
    gate = yaml.safe_load((INFRA / "gate.compose.yml").read_text(encoding="utf-8"))
    argv = shlex.split(str(gate["services"]["gate"]["command"]))
    assert argv[:2] == ["sh", "-c"] and len(argv) == 3, (
        f"the gate command is no longer one `sh -c` script: {argv[:3]}")
    lexer = shlex.shlex(argv[2], posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    # shlex keeps a RUN of operator characters as one token (`);`), so split it.
    tokens = []
    for token in lexer:
        if token and set(token) <= set(lexer.punctuation_chars):
            tokens += re.findall(r"&&|\|\||;;|>>|<<|[;()|&<>]", token)
        else:
            tokens.append(token)
    return tokens


def test_the_gate_never_reuses_a_compiled_graph_it_has_not_checked():
    """A file that exists is not a file that is current.

    Found 2026-10-01 gating the dev→main promotion: the compile step ran only
    `if [ ! -f …/compiled_graph.json.gz ]`, the build directory is a bind of the
    HOST's checkout, and that checkout held a graph compiled on 2026-08-13 —
    13,362,547 bytes, where a fresh build of the current `phpp/` is 13,537,610.
    Every gate since had read it. The serial_perf phase failed twice in a fresh
    container with that artefact and passed when the graph was rebuilt.

    So the shell must not decide reuse at all. The decision belongs to
    `python -m phpp.build --if-stale`, which compares `build/build_manifest.json`
    with the current source, workbook, parser and schema, and the gate must reach
    it on every run: not inside a conditional, not short-circuited, never with its
    failure swallowed. A bare `python -m phpp.build` (always rebuild) is also safe.
    """
    tokens = _gate_script_tokens()
    script = " ".join(tokens)

    assert tokens[:2] == ["set", "-e"], (
        "the gate script no longer starts with `set -e`, so a failed graph build "
        "would fall through into a suite that reads the old artefact.")

    named = [t for t in tokens if t.endswith((".json.gz", "build_manifest.json"))]
    assert not named, (
        f"the gate script names {named}: whether a compiled artefact may be reused "
        "is decided by `phpp.build --if-stale` against its manifest, never by the "
        "shell. `[ -f … ]` is how a 2026-08-13 graph reached a 2026-10-01 gate.")

    calls = [i for i, t in enumerate(tokens) if t == "phpp.build"]
    assert calls, "the gate never runs `python -m phpp.build`"
    for i in calls:
        assert tokens[i - 2:i] == ["python", "-m"], tokens[i - 2:i + 1]
        start = max((j for j in range(i) if tokens[j] == ";"), default=-1) + 1
        end = next((j for j in range(i, len(tokens)) if tokens[j] == ";"), len(tokens))
        before, after = tokens[start:i - 2], tokens[i + 1:end]
        args = [t for t in after if t != ")"]
        assert args in ([], ["--if-stale"]), (
            f"`python -m phpp.build {' '.join(args)}`: only `--if-stale` (reuse "
            "when the manifest matches) or no flag (always rebuild) cannot reuse "
            "an artefact nobody checked.")
        in_subshell = len(before) == 4 and before[:2] == ["(", "cd"] and before[3] == "&&"
        assert (before == [] or in_subshell) and after == args + [")"] * in_subshell, (
            f"the build runs as `{' '.join(tokens[start:end])}`: it must be a "
            "statement of its own (optionally `(cd <dir> && …)`), so nothing can "
            "skip it and nothing can swallow its failure.")
        opened = sum(tokens[j] in ("if", "case", "while", "until", "for")
                     and (j == 0 or tokens[j - 1] in (";", "&&", "||", "(", "then", "do", "else"))
                     for j in range(start))
        closed = sum(tokens[j] in ("fi", "esac", "done") for j in range(start))
        assert opened == closed, (
            f"`python -m phpp.build` sits inside a shell conditional or loop "
            f"({script[:200]}…); the manifest check must run on every gate.")


@pytest.mark.parametrize("change", [
    "edit a module", "add a module", "rename a module", "change the workbook",
    "swap in another graph", "lose the knowledge file", "bump the schema",
    "change the parser", "lose the manifest", "corrupt the manifest",
])
def test_the_manifest_refuses_every_artefact_a_build_would_not_write_now(
        tmp_path, monkeypatch, change):
    """The other half of the guard above: `--if-stale` is only as good as this.

    Each change is one way an artefact on disk stops being what the build would
    write now. The 2026-08-13 graph was "edit a module" and "lose the manifest" at
    once; "swap in another graph" is a hand-copied or recalculated file beside a
    manifest that still describes the old one.
    """
    from phpp import build_manifest as bm

    pkg = tmp_path / "phpp"
    pkg.mkdir()
    (pkg / "graph_engine.py").write_text("RULE = 1\n", encoding="utf-8")
    (pkg / "extract.py").write_text("LABELS = 1\n", encoding="utf-8")
    workbook = tmp_path / "AKTUELL.xlsx"
    workbook.write_bytes(b"workbook-v1")
    graph, knowledge = tmp_path / "compiled_graph.json.gz", tmp_path / "knowledge.json.gz"
    graph.write_bytes(b"graph-v1")
    knowledge.write_bytes(b"knowledge-v1")
    manifest = tmp_path / "build_manifest.json"
    artefacts = [graph, knowledge]

    bm.write(manifest, bm.current_inputs(pkg, workbook), artefacts)
    assert bm.stale_reasons(manifest, bm.current_inputs(pkg, workbook), artefacts) == []

    if change == "edit a module":
        (pkg / "graph_engine.py").write_text("RULE = 2\n", encoding="utf-8")
    elif change == "add a module":
        (pkg / "compact_graph.py").write_text("", encoding="utf-8")
    elif change == "rename a module":
        (pkg / "extract.py").rename(pkg / "extract_v2.py")
    elif change == "change the workbook":
        workbook.write_bytes(b"workbook-v2")
    elif change == "swap in another graph":
        graph.write_bytes(b"graph-2026-08-13")
    elif change == "lose the knowledge file":
        knowledge.unlink()
    elif change == "bump the schema":
        monkeypatch.setattr(bm, "SCHEMA", bm.SCHEMA + 1)
    elif change == "change the parser":
        monkeypatch.setattr(bm, "_parser_version", lambda: "0.0-other")
    elif change == "lose the manifest":
        manifest.unlink()
    elif change == "corrupt the manifest":
        manifest.write_text("{not json", encoding="utf-8")

    reasons = bm.stale_reasons(manifest, bm.current_inputs(pkg, workbook), artefacts)
    assert reasons, f"after '{change}' the manifest still vouches for the artefacts"


def test_if_stale_rebuilds_on_a_mismatch_and_only_then(tmp_path, monkeypatch):
    """The entry point the gate calls, driven end to end with the compile stubbed.

    A build that dies must leave no manifest behind, or the half-written artefact
    of a failed run would be reused by the next one.
    """
    pytest.importorskip("openpyxl")
    from phpp import build

    pkg = tmp_path / "phpp"
    pkg.mkdir()
    (pkg / "graph_engine.py").write_text("RULE = 1\n", encoding="utf-8")
    workbook = tmp_path / "AKTUELL.xlsx"
    workbook.write_bytes(b"workbook-v1")
    out = tmp_path / "build"
    monkeypatch.setattr(build, "PACKAGE_DIR", pkg)
    monkeypatch.setattr(build, "WORKBOOK_REFERENCE", workbook)
    monkeypatch.setattr(build, "BUILD_DIR", out)
    monkeypatch.setattr(build, "GRAPH_CACHE", out / "compiled_graph.json.gz")
    monkeypatch.setattr(build, "KNOWLEDGE_CACHE", out / "knowledge.json.gz")
    monkeypatch.setattr(build, "MANIFEST", out / "build_manifest.json")

    compiles = []

    def fake_graph(force=False):
        compiles.append(workbook.read_bytes())
        build.GRAPH_CACHE.write_bytes(b"graph from " + workbook.read_bytes())
        return object()

    def fake_knowledge(model=None, force=False):
        build.KNOWLEDGE_CACHE.write_bytes(b"knowledge from " + workbook.read_bytes())

    monkeypatch.setattr(build, "build_graph", fake_graph)
    monkeypatch.setattr(build, "build_knowledge_cache", fake_knowledge)

    # The 2026-10-01 state: artefacts on disk, no manifest. Not trusted.
    out.mkdir()
    build.GRAPH_CACHE.write_bytes(b"graph-2026-08-13")
    build.KNOWLEDGE_CACHE.write_bytes(b"knowledge-2026-08-13")
    assert build.build_if_stale() is True and len(compiles) == 1
    assert build.MANIFEST.is_file()

    assert build.build_if_stale() is False and len(compiles) == 1, (
        "a matching manifest must spare the ~73 s rebuild")

    workbook.write_bytes(b"workbook-v2")
    assert build.build_if_stale() is True and len(compiles) == 2

    def dying_graph(force=False):
        raise RuntimeError("compile died")

    monkeypatch.setattr(build, "build_graph", dying_graph)
    (pkg / "graph_engine.py").write_text("RULE = 2\n", encoding="utf-8")
    with pytest.raises(RuntimeError):
        build.build_if_stale()
    assert not build.MANIFEST.exists(), (
        "a failed build left the previous manifest vouching for what it left behind")


def test_the_gate_routes_its_single_workbook_mount_to_all_three_fixtures():
    """The slow suite's third workbook must follow the same host override."""
    import yaml

    gate = yaml.safe_load((INFRA / "gate.compose.yml").read_text(encoding="utf-8"))["services"]["gate"]
    env = gate["environment"]
    assert env.get("PLATFORM_PHPP_WORKBOOK_DIR") == "/repo/testdata/phpp", (
        "the canonical gate leaves Flora at /repo/data instead of the mounted "
        "licensed workbook directory")
    assert any("${PLATFORM_WORKBOOK_DIR:-../testdata}:/repo/testdata:ro" in volume
               for volume in gate["volumes"]), (
        "the licensed workbook override no longer mounts at /repo/testdata")


# ═══════════════════════════════════════════════════════════════════════════
# 10. A named volume that shadows what the image ships.
# ═══════════════════════════════════════════════════════════════════════════

#: What `infra/ai-svc.Dockerfile` copies into the image and a deploy must keep
#: current in the volume mounted over it. Not every COPY: only the paths a
#: re-index MOVES. The 1.2 GB `.fastembed_cache` is identical between builds, so
#: copying it would add minutes to every deploy for no change.
_SHADOWED_PATHS = ("vectors.npz", "chunks.jsonl", "manifest.json",
                   "retrieval_env.json")


def test_the_deploy_unshadows_the_corpus_the_image_ships():
    """A named volume over a COPYed path silently freezes it at first `up`.

    The Dockerfile copies the Qdrant store, `chunks.jsonl` and both manifests
    into `/srv/data/knowledge`. `docker-compose.prod.yml` mounts `app_data` at
    `/srv/data`, on top of them. Docker populates an EMPTY named volume from the
    image exactly once — on the first `up` — and never again, so production has
    served the corpus that volume was created with on 2026-08-26 through every
    deploy since, and the Dockerfile's claim that "rolling back the code rolls
    back the corpus with it" was false from that moment.

    The stale bytes are not what makes this worth a guard. It is that a
    re-indexed corpus, committed and deployed, would go NOWHERE, with every gate
    green — the exact shape of "a check that cannot reach what it guards".

    So the mount and the sync are asserted TOGETHER. Remove the sync and this
    fails; add another volume over another COPYed path and it fails until that
    path is synced too.
    """
    import yaml
    dockerfile = (INFRA / "ai-svc.Dockerfile").read_text(encoding="utf-8")
    copies = re.findall(r"^COPY\s+(?:--\S+\s+)*\S+\s+(/srv/\S+|\S+/)\s*$",
                        dockerfile, re.M)
    assert copies, "the Dockerfile COPYs nothing — this guard must move"

    services = yaml.safe_load(COMPOSE_PROD.read_text(encoding="utf-8"))["services"]
    mounts = [v.split(":")[1] for v in services["backend"]["volumes"]
              if len(v.split(":")) >= 2 and v.split(":")[1].startswith("/srv")]
    assert mounts, "the backend mounts nothing under /srv — this guard must move"

    # Does any mount sit at or above the corpus the image ships?
    shadowing = [m for m in mounts if "/srv/data".startswith(m) or m == "/srv/data"]
    if not shadowing:
        return          # nothing shadows it; no sync is needed

    prod = [s for s in _deploy_steps()
            if "up -d" in str(s.get("with", {}).get("script", ""))
            and s.get("if") is not None
            and _eval_if(str(s["if"]), ref_name="main", provisioned="false")]
    assert prod, "no production deploy step found — this guard must move"
    script = prod[0]["with"]["script"]
    lines = [ln for ln in script.splitlines()
             if ln.strip() and not ln.lstrip().startswith("#")]
    body = "\n".join(lines)

    assert "/srv/data/knowledge" in body, (
        f"{shadowing} shadows the corpus the image COPYs into "
        "/srv/data/knowledge, and the deploy never copies it into the volume. "
        "Every re-index would deploy to nowhere, with every gate green.")
    missing = [p for p in _SHADOWED_PATHS if p not in body]
    assert not missing, (
        f"the deploy syncs the corpus but not {missing} — a re-index that moves "
        "one of those would still deploy to nowhere.")
    stop_at = body.find("stop backend")
    sync_at = body.find("/srv/data/knowledge")
    assert 0 <= stop_at < sync_at, (
        "the corpus is copied into the volume without stopping the backend "
        "first. Qdrant holds an exclusive lock on the store directory; "
        "overwriting it under a live reader corrupts rather than updates.")


def test_no_document_still_claims_a_rollback_rolls_back_the_corpus():
    """The Dockerfile said it for a year, and the volume made it false.

    A comment that states a property the deployment does not have sends the next
    reader looking for a bug somewhere else entirely.
    """
    claim = re.compile(r"rolling back the code rolls back the corpus", re.I)
    offenders = []
    for path in [INFRA / "ai-svc.Dockerfile", COMPOSE_PROD,
                 REPO / "docs" / "deployment.md"]:
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in claim.finditer(text):
            window = text[max(0, match.start() - 400):match.start()]
            # Quoting the false claim in order to correct it is allowed.
            if "false" in window.lower() or "used to" in window.lower():
                continue
            offenders.append(path.name)
    assert not offenders, (
        f"{offenders} still assert that a rollback rolls back the corpus. The "
        "app_data volume shadows /srv/data/knowledge, so it does not.")


# ═══════════════════════════════════════════════════════════════════════════
# 11. The portable index is what ships (R2.4, 2026-09-07).
# ═══════════════════════════════════════════════════════════════════════════


def test_the_image_ships_the_portable_index_and_not_the_qdrant_directory():
    """`vectors.npz` replaced `vectors/`, and both must not be true at once.

    The on-disk Qdrant store is a directory under an exclusive flock — the reason
    this service could only ever run one worker, and 55 MB of tracked binary in a
    history that is never rewritten. `app/rag.py` prefers the archive and falls back
    to the directory when the archive is refused, which is right for a developer's
    tree and wrong for an image: a directory shipped beside the archive is a silent
    standby corpus that a digest mismatch would quietly promote, months out of date,
    with every gate green. That is the same defect as the volume-shadowing one this
    file already guards, wearing different clothes.
    """
    lines = [ln for ln in (INFRA / "ai-svc.Dockerfile").read_text(
        encoding="utf-8").splitlines() if not ln.lstrip().startswith("#")]
    body = "\n".join(lines)

    assert "data/knowledge/vectors.npz" in body, (
        "the image does not COPY data/knowledge/vectors.npz — the runtime has no "
        "index to build its in-process collection from")
    assert not re.search(r"COPY\s+(?:--\S+\s+)*data/knowledge/vectors/\s", body), (
        "the image still COPYs the Qdrant directory beside the portable index. "
        "rag._open_store falls back to it, so a refused archive would silently "
        "serve whatever that directory holds instead of failing loudly.")


def test_the_deploy_removes_the_qdrant_directory_the_volume_may_still_hold():
    """The volume outlives the image, and it was populated when `vectors/` shipped.

    `app_data` was created on 2026-08-26 with a Qdrant directory in it. Nothing
    deletes a path from a named volume just because the image stopped shipping it —
    so without an explicit `rm`, every deploy from here on leaves a 2026-08 corpus
    sitting under the new one, ready to be used the first time the archive is
    refused for any reason at all.
    """
    prod = [s for s in _deploy_steps()
            if "up -d" in str(s.get("with", {}).get("script", ""))
            and s.get("if") is not None
            and _eval_if(str(s["if"]), ref_name="main", provisioned="false")]
    assert prod, "no production deploy step found — this guard must move"
    body = "\n".join(ln for ln in prod[0]["with"]["script"].splitlines()
                     if ln.strip() and not ln.lstrip().startswith("#"))
    assert re.search(r"rm\s+-rf\s+/vol/knowledge/vectors(\s|$)", body), (
        "the deploy never removes /vol/knowledge/vectors from the volume, so the "
        "superseded Qdrant directory stays available as a silent fallback corpus")


# ---------------------------------------------------------------------------
# Every secret the deployment declares has a row saying how to rotate it.
# ---------------------------------------------------------------------------

#: Variables in `.env.prod.example` whose names look like a credential and are
#: not one. Each needs a reason, because the alternative to a reason is a
#: growing list nobody dares prune.
_NOT_A_SECRET = {
    # Public halves of credential pairs. The client id is in the login URL of
    # every session; the key ENV NAME is a pointer, not a key.
    "GOOGLE_CLIENT_ID": "public — it appears in the OAuth redirect",
    "PLATFORM_LLM_KEY_ENV": "names the variable that holds the key, not the key",
    # A path and a command, both of which merely REFER to a secret.
    "PLATFORM_BACKUP_PUSH_CMD": "a command line; the token it uses lives in rclone.conf",
    "RCLONE_CONFIG_PATH": "a filesystem path",
}

#: `NAME=` at the start of a line, optionally commented OUT (`#NAME=`), which is
#: how `.env.prod.example` ships an off-by-default block. Deliberately NOT
#: `#  prose mentioning NAME=`: this repository has four recorded cases of a
#: guard that passed by reading its own explanatory text after the behaviour it
#: checked had been deleted.
_DECLARATION = re.compile(r"^#?([A-Z][A-Z0-9_]*)=", re.M)

_LOOKS_SECRET = re.compile(r"(SECRET|PASSWORD|_KEY$|_KEY_ID$|TOKEN)")


def _declared_secrets() -> set[str]:
    text = (INFRA / ".env.prod.example").read_text(encoding="utf-8")
    return {n for n in _DECLARATION.findall(text)
            if _LOOKS_SECRET.search(n) and n not in _NOT_A_SECRET}


def test_every_declared_secret_has_a_rotation_row():
    """`docs/deployment.md` says "This is that table". It has to stay that.

    THE GAP THIS CLOSES IS ONE I MADE. P6.2 added `LITESTREAM_ACCESS_KEY_ID` and
    `LITESTREAM_SECRET_ACCESS_KEY` to `.env.prod.example` and did not add them to
    the rotation table — which was invisible, because the table had no reader.
    That is the same read/write asymmetry this branch has been finding all along:
    a producer publishing something no consumer checks.

    The table's own preamble records what the absence already cost — a Drive
    OAuth token exposed in a transcript and not rotated, "because nothing said
    what rotating it would involve". A secret with no row is that situation
    waiting to recur.
    """
    doc = (REPO / "docs" / "deployment.md").read_text(encoding="utf-8")
    table = doc.split("## Secrets, and how each one is rotated", 1)
    assert len(table) == 2, (
        "the rotation section is gone or renamed; this guard names it verbatim")
    rows = table[1].split("\n## ", 1)[0]

    declared = _declared_secrets()
    assert declared, (
        "no secrets were found in .env.prod.example — the pattern stopped "
        "matching and this guard would now pass on an empty set")

    missing = sorted(n for n in declared if n not in rows)
    assert not missing, (
        f"declared in infra/.env.prod.example with no row in the rotation "
        f"table: {missing}. Add one saying where it lives, how to rotate it, "
        f"and what rotating it costs.")


def test_the_rotation_guard_reads_declarations_and_not_prose():
    """ANTI-VACUITY, and specific to how the previous four guards here failed.

    `.env.prod.example` is ~40 % explanatory comments, and its Litestream block
    NAMES every variable in prose before declaring it. If `_DECLARATION` matched
    that prose, the guard above would keep passing after a real declaration was
    deleted. So: the prose stays, the declarations go, and the set must empty.
    """
    text = (INFRA / ".env.prod.example").read_text(encoding="utf-8")
    without = "\n".join(ln for ln in text.splitlines()
                        if not _DECLARATION.match(ln))
    assert "LITESTREAM_ACCESS_KEY_ID" in without, (
        "the sample file no longer explains the Litestream key in prose, so this "
        "test is not proving anything — point it at another documented secret")
    survivors = {n for n in _DECLARATION.findall(without)
                 if _LOOKS_SECRET.search(n) and n not in _NOT_A_SECRET}
    assert not survivors, (
        f"these were matched out of comment prose rather than declarations: "
        f"{sorted(survivors)}")


# ---------------------------------------------------------------------------
# The optional stacks stay optional — P6.2 (Litestream) and P6.5 (Metabase).
# ---------------------------------------------------------------------------

#: What `docker compose -f docker-compose.prod.yml up -d` must start, and
#: nothing else. Everything added since is behind a profile ON PURPOSE: a
#: replicator or a JVM that starts by surprise on a 7.8 GiB box takes the
#: backend down with it.
_PRODUCTION_SERVICES = {"caddy", "frontend", "oauth2-proxy", "oauth2-proxy-api",
                        "backend"}


def _compose_services() -> dict:
    import yaml
    doc = yaml.safe_load(COMPOSE_PROD.read_text(encoding="utf-8"))
    return doc.get("services", {})


def test_the_optional_stacks_do_not_start_with_a_plain_up():
    """A profile is the only thing keeping three new services out of production.

    Asserted in BOTH directions, because each is a different accident. A new
    service losing its `profiles:` key starts a replicator or a 1 GiB JVM on the
    next deploy; a production service GAINING one silently stops deploying, and
    that failure is quiet until somebody notices the site is gone.
    """
    default = {name for name, body in _compose_services().items()
               if not (body or {}).get("profiles")}
    assert default == _PRODUCTION_SERVICES, (
        f"a plain `up -d` would start {sorted(default)}; production is "
        f"{sorted(_PRODUCTION_SERVICES)}. Extra means an optional service lost "
        f"its `profiles:`; missing means a production one gained one.")


def test_no_optional_variable_can_refuse_the_whole_file():
    """THE BUG THIS BRANCH ALREADY HIT, kept fixed.

    `docker compose` interpolates the ENTIRE file before it looks at profiles.
    So a `${LITESTREAM_BUCKET:?…}` on a service nobody asked for does not fail
    the replication profile — it fails `up -d backend`, in production, for a
    feature that is switched off. The first draft of P6.2 did exactly that.

    The fix was `:-` plus a runtime `sh -c` guard inside the container, which
    refuses with a sentence at the only moment the values are actually needed.
    This guard is what keeps someone from "hardening" it back.
    """
    services = _compose_services()
    optional = {name for name, body in services.items()
                if (body or {}).get("profiles")}
    assert optional, "no profiled services found — this guard checks nothing"

    import yaml

    def _vars(names: set[str]) -> set[str]:
        """Every `${NAME}` anywhere in these services — not just `environment:`.

        Dumped back to YAML rather than walked, because a placeholder is just as
        fatal in `command:`, `volumes:` or `image:` as it is in an environment
        mapping: compose interpolates all of them in one pass.
        """
        found: set[str] = set()
        for name in names:
            text = yaml.dump(services[name], default_flow_style=False)
            found |= {v for v, _ in _INTERP.findall(text)}
        return found

    only_optional = _vars(optional) - _vars(_PRODUCTION_SERVICES)
    assert only_optional, (
        "the optional services reference no variable of their own — either the "
        "stacks were removed or this guard stopped finding them")

    refusing = sorted(v for v in only_optional
                      if _stops_the_deploy(COMPOSE_PROD, v, present=False))
    assert not refusing, (
        f"{refusing} use `:?` on a service that is behind a profile. compose "
        f"interpolates the whole file before it reads profiles, so this refuses "
        f"a PLAIN `up -d` in production for a feature that is switched off. Use "
        f"`:-` and guard at runtime inside the container.")


# ---------------------------------------------------------------------------
# Nothing under infra/ runs an unpinned image.
# ---------------------------------------------------------------------------

#: `repo/name:tag` or `repo/name@sha256:…`, as written in a compose file or in a
#: check script's image constant. Deliberately anchored on the `/`, because a
#: bare `python:3.11` in a comment is prose and `${BACKEND_IMAGE:-ghcr.io/...}`
#: is the thing.
_IMAGE_REF = re.compile(
    r"([a-z0-9][a-z0-9._-]*(?:\.[a-z]{2,}|:\d+)?/[a-z0-9][a-z0-9._/-]*)"
    r"(?::([A-Za-z0-9][\w.-]*)|@sha256:([0-9a-f]{64}))")


def _image_refs() -> list[tuple[str, str, str]]:
    """(file, image, tag) for every image reference under infra/."""
    out: list[tuple[str, str, str]] = []
    for path in sorted(INFRA.rglob("*")):
        if path.suffix not in {".yml", ".yaml", ".py"} or not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue          # a comment naming an image is not running one
            for repo, tag, digest in _IMAGE_REF.findall(stripped):
                if "image" not in line.lower() and not digest:
                    continue      # only lines that actually select an image
                out.append((path.relative_to(REPO).as_posix(), repo,
                            tag or f"@sha256:{digest}"))
    return out


def test_no_infra_image_floats_on_a_moving_tag():
    """`:latest` is not a version, and this one was under a comment saying it was.

    `infra/checks/litestream_drill.py` pinned Litestream and MinIO on adjacent
    lines — `litestream/litestream:0.5` and `minio/minio:latest` — beneath a
    comment reading "Pinned, like every other image this repository runs". A
    drill whose own tooling changes underneath it cannot tell "the replica broke"
    from "MinIO changed", which is the one distinction a drill exists to make.

    `main` is included because a branch name moves exactly like `latest` does;
    `${BACKEND_IMAGE:-…:main}` is the deploy's own deliberate exception and is
    listed rather than pattern-matched away.
    """
    moving = {"latest", "main", "master", "edge", "stable", "dev"}
    # THIS REPOSITORY'S OWN IMAGES, tracking the branch they are built from.
    # `:main` and `:dev` move on purpose — that is what a deploy IS — and pinning
    # them to a digest would mean editing this file on every push. The exception
    # is the pair (file, image), never the tag alone, so a third-party image
    # cannot inherit it.
    allowed = {
        (f"infra/docker-compose.{env}.yml", f"ghcr.io/alvarovaqueroserantes/phcopilot/platform-{svc}")
        for env in ("prod", "dev") for svc in ("api", "web")
    }
    refs = _image_refs()
    assert refs, "no image references found under infra/ — the pattern broke"

    floating = sorted({(f, i, t) for f, i, t in refs
                       if t in moving and (f, i) not in allowed})
    assert not floating, (
        f"these run a moving tag: {floating}. Pin a version or a digest, or add "
        f"it to `allowed` with the reason it must float.")
