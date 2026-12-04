"""Who is asking, what they are allowed to see, and why the header can be believed.

This platform has no login of its own and deliberately does not grow one. It sits
behind a reverse proxy that authenticates the caller and stamps their e-mail on
every request it forwards. In production that is oauth2-proxy in *reverse-proxy*
mode against Google OIDC, which injects ``X-Forwarded-Email``;
``infra/docker-compose.prod.yml`` is the authority on that name, and the
``X-Auth-Request-*`` spellings belong to oauth2-proxy's ``forward_auth`` mode and
are not what runs here. That header **is** the identity: no password to store, no
reset flow, no session table, no second place for an account to drift out of sync.

THE TRUST BOUNDARY, STATED PRECISELY
------------------------------------
The header is believed because of two facts, not because of one convention:

* the proxy **replaces** the identity headers on the request it forwards, so no
  caller can dictate who they are; and
* **the backend cannot be reached except through that proxy.**

The second fact is the load-bearing one, and it is the one that can quietly stop
being true — so it is not left as a comment. It is guaranteed by two different
mechanisms, and each is checked where it can be:

* **In production the topology is the guarantee.** Caddy owns 80/443 and is the
  only process with published ports; the backend and the frontend sit on a
  private Docker network with none at all (``infra/docker-compose.prod.yml``,
  ``infra/Caddyfile``). The address a request arrived on says nothing there — it
  is a container address, not loopback — which is why that deployment sets
  ``PLATFORM_OWNER_HEADER_REQUIRES_LOOPBACK=0``. Refusing on the bind address would
  500 every request while proving nothing.
* **On a single host the bind address is the guarantee**, and it is asserted
  rather than assumed. :func:`loopback_violation` checks it against reality on
  every request (the address the request actually *arrived on*, from the ASGI
  ``server`` scope) and the caller refuses loudly rather than serving a request
  whose identity it cannot justify; :func:`bind_host_violation` asks the same
  question once at startup, from the command line the operator typed.

WHAT THIS DOES **NOT** DEFEND AGAINST, HONESTLY
-----------------------------------------------
Any **local process** on this machine can forge the header against
``127.0.0.1:8011``. That is not a new exposure and no machinery here would close
it: the same process can read ``data/arx.sqlite3`` (mode 0644) and
``ai-svc/data/uploads`` (0755) directly, byte for byte, with no HTTP at all.
Forging the header buys it a slower, rate-limited, more traceable path to data it
can already ``cat`` — strictly *less* than the filesystem already grants.

**The trust boundary is the machine, not the port. Anyone with a shell here is
already inside it.** Peer-address verification would not change that, and it
could not work either: every request the platform is meant to serve arrives from
the proxy, so the peer address is the *proxy's* — one container address on the
private Docker network in production, ``127.0.0.1`` on a single host — and it is
the same for every caller Google authenticated. It identifies the hop, never the
person. The argument for not building peer verification does not rest on that:
it rests on the filesystem, which is measured above.

The one local actor that can reach the port but *cannot* read the filesystem is
a **browser page**, and on 2026-08-24 that stopped being theoretical: an upload
filename of ``"../../../../tmp/platform_pwned_dir/PWNED.xlsx"`` returned 200 and
created the directory tree, reachable cross-origin with no preflight because
``multipart/form-data`` is CORS-simple. The defence is a Host allowlist against
DNS rebinding — a transport concern rather than an identity one, but a real one:
``settings.ALLOWED_HOSTS`` now carries it and ``main.py`` installs ``HostGate``
next to the owner gate — deliberately not Starlette's ``TrustedHostMiddleware``;
the paragraph headed "why it is not Starlette's TrustedHostMiddleware" in
``main.py`` carries the reasoning. The filename itself is
*rejected*, not sanitised, in ``uploads_store.visible_path``.

TWO RULES THAT MAKE THIS SAFE RATHER THAN MERELY CONVENIENT
-----------------------------------------------------------
1. **The header is trusted only when it is configured.** ``settings.OWNER_HEADER``
   names it. Empty — the local default — means single-owner mode: every request
   belongs to ``settings.DEFAULT_OWNER``. A header that is read but not enforced
   is worse than no identity at all, which is why ``settings.OWNER_REQUIRED`` now
   *defaults to on* whenever a header is named.
2. **The owner is a filter, not a decoration.** Every read of a conversation or
   an uploaded workbook goes through :func:`owner_of` and is scoped to it —
   including ``/files/{id}/download``, which until 2026-08-25 resolved an
   *unregistered* file by globbing the upload directory and so served it to
   anyone authenticated. The sentence above was false while that stood, which is
   why it now names the route rather than merely asserting the rule. The
   2026-08-23 audit found the opposite: ``file_id`` was interpolated into a glob,
   so ``file_id="*"`` resolved to whichever workbook the filesystem happened to
   list first — someone else's — and the evidence ledger then cited it as the
   caller's own. A true number about the wrong building is the worst answer this
   platform can give.

``normalise`` lower-cases and trims, so ``user-699a6d@example.com`` and ``user-699a6d@example.com`` are
one person rather than two silos.
"""
from __future__ import annotations

import ipaddress
import os
import re
from typing import Any, Optional

from .settings import settings

#: An upload id as :func:`uuid.uuid4().hex` produces it. Anything else is not an
#: id — it is a pattern, a path fragment or a typo, and it never reaches the
#: filesystem. Mirrors ``phpp_brain._UPLOAD_ID_RE``.
UPLOAD_ID_RE = re.compile(r"^[0-9a-f]{32}$")

#: Owner string for a request the platform could not attribute. Kept distinct
#: from DEFAULT_OWNER so "nobody said who this is" and "single-user laptop" are
#: never the same bucket in the data.
ANONYMOUS = "anonymous"


def normalise(owner: Any) -> str:
    """One canonical spelling per person."""
    text = str(owner or "").strip().lower()
    return text[:320]


def valid_upload_id(file_id: Any) -> bool:
    """Whether ``file_id`` is an id at all — checked before any filesystem use."""
    return bool(file_id) and bool(UPLOAD_ID_RE.match(str(file_id)))


def owner_of(request: Optional[Any]) -> str:
    """The caller's identity for this request.

    Reads ``settings.OWNER_HEADER`` when one is configured, falls back to
    ``settings.DEFAULT_OWNER`` when it is not (single-owner mode), and returns
    :data:`ANONYMOUS` when a header is configured but absent — which
    ``settings.OWNER_REQUIRED`` can turn into a refusal at the route.
    """
    header = (settings.OWNER_HEADER or "").strip()
    if not header:
        return normalise(settings.DEFAULT_OWNER) or "local"
    raw = ""
    if request is not None:
        try:
            # Starlette's Headers are case-insensitive; a plain dict is not, and
            # this function is called with both (routes, and tests/tools that
            # hand it a stub). Try the configured spelling, then the lower-cased
            # one, so the case of a header name never decides who someone is.
            headers = request.headers
            raw = headers.get(header) or headers.get(header.lower()) or ""
        except Exception:  # noqa: BLE001 — a malformed request must not 500 here
            raw = ""
    return normalise(raw) or ANONYMOUS


def client_ip(request: Optional[Any]) -> str:
    """The caller's address, counted from the RIGHT of ``X-Forwarded-For``.

    Behind a proxy ``request.client.host`` is the proxy, so a per-IP rate limit
    became one global bucket shared by every user on the internet (2026-08-23
    audit). ``X-Forwarded-For`` is the fix, and reading it from the correct end
    is the rest of it.

    THE LEFT-MOST ENTRY IS THE CALLER'S TO WRITE. This function used to return
    it — "the caller as the edge saw it" — which is true only if the edge
    REPLACES the header. Caddy appends by default and the Caddyfile said nothing,
    so a caller sending ``X-Forwarded-For: 9.9.9.9`` produced ``9.9.9.9, <real>``
    and owned the left-most entry. A fresh fake value per request is a fresh
    bucket per request, and the limiter counts to one for ever.

    Counting from the right cannot be forged: a caller can PREPEND anything and
    APPEND nothing. ``settings.TRUSTED_PROXY_HOPS`` is how many proxies stand
    between the hop that recorded the caller and this process, so the caller is
    at ``-(hops + 1)``. See that setting for the measured topology.

    A chain SHORTER than the configured depth falls back to the socket peer
    rather than to whatever entry happens to be left. A short chain means the
    request did not come the way this deployment says it does, and picking the
    nearest entry there is picking the caller's own value again.
    """
    if request is None:
        return "unknown"
    try:
        peer = request.client.host if request.client else ""
        fwd = request.headers.get("x-forwarded-for") or ""
        parts = [p.strip() for p in fwd.split(",") if p.strip()]
        if parts:
            hops = int(getattr(settings, "TRUSTED_PROXY_HOPS", 0) or 0)
            index = len(parts) - 1 - max(hops, 0)
            if index >= 0:
                return parts[index][:64]
        return peer or "unknown"
    except Exception:  # noqa: BLE001
        return "unknown"


def header_configured() -> bool:
    """Whether an identity header is named — i.e. whether this is multi-user."""
    return bool((settings.OWNER_HEADER or "").strip())


def may_adopt_unregistered_upload() -> bool:
    """Whether a file with no registry row may be claimed by whoever reads it.

    ``_uploaded_path`` used to answer yes, always: a **read** performed a
    **write** that assigned ownership, so on 2026-08-24 a second authenticated
    owner could ``GET`` an unregistered file id, become its owner, and lock the
    person who uploaded it out of their own workbook (measured:
    ``before=None  B-read=200  after=client  A-read=404``). Unregistered files
    are not hypothetical — ``conversations.register_upload`` swallows every
    exception and only logs, and 611 rows on this machine predate the registry
    entirely.

    Adoption is a **migration** behaviour, not a request behaviour. On a laptop
    (no header) there is exactly one person, the intent is honest, and refusing
    would orphan that history for no gain. The moment a header names people,
    "nobody has claimed this" means "not yours", and the owner comes from
    ``scripts/migrate_uploads_cas.py --adopt-owner`` / ``scripts/remap_owner.py``,
    run once at cutover — never from whoever happened to ask first.
    """
    return not header_configured()


def _argv_option(argv: list[str], *names: str) -> str:
    """The value of ``--opt X`` or ``--opt=X`` in ``argv``, or ``""``."""
    for i, tok in enumerate(argv):
        for name in names:
            if tok == name and i + 1 < len(argv):
                return str(argv[i + 1])
            if tok.startswith(name + "="):
                return tok.split("=", 1)[1]
    return ""


def configured_bind_host() -> str:
    """The address this process was TOLD to bind, or ``""`` when it cannot tell.

    Read from ``uvicorn --host`` on the command line, then from the environment
    variables uvicorn itself honours. ``""`` means "not knowable from here" — a
    gunicorn worker, an embedded server, a test — and "not knowable" must never
    be spelled "unsafe", the same rule :func:`is_loopback` follows.
    """
    import sys
    host = _argv_option(list(sys.argv), "--host")
    if not host:
        host = (os.environ.get("UVICORN_HOST") or "").strip()
    return host.strip()


def bind_host_violation() -> Optional[str]:
    """The loopback precondition, checked ONCE at startup instead of per request.

    ``loopback_violation`` asks the socket and is exactly right per request — but
    it is asked by a request, and the probes are curled on loopback. A container
    that binds ``0.0.0.0`` with an identity header configured therefore reports
    **healthy on 127.0.0.1 while answering 500 to every real user**, which is the
    worst shape a failure can take: a green checkmark over a dead service. That
    is not hypothetical either — ``infra/ai-svc.Dockerfile`` binds ``0.0.0.0``,
    so any containerised deployment that names an identity header without also
    declaring ``PLATFORM_OWNER_HEADER_REQUIRES_LOOPBACK=0`` is exactly this
    combination.

    So the same question is asked before the first request, from the command
    line the operator typed. ``0.0.0.0`` and ``::`` are unspecified addresses:
    they accept routable traffic, which is what the check is about. A hostname,
    or no ``--host`` at all, is unjudgeable and returns ``None``.
    """
    if not header_configured():
        return None
    if not getattr(settings, "OWNER_HEADER_REQUIRES_LOOPBACK", True):
        return None
    host = configured_bind_host()
    if not host:
        return None
    text = host.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    try:
        addr = ipaddress.ip_address(text)
    except ValueError:
        return None                      # a hostname: cannot judge, do not refuse
    if addr.is_loopback:
        return None
    return (f"this process is bound to {host!r}, not loopback, while the identity "
            f"header {settings.OWNER_HEADER!r} is configured. On a single host "
            f"the loopback bind IS the guarantee that the header was stripped "
            f"and re-stamped by the authenticating proxy; on a routable bind it "
            f"is forgeable by anyone who can reach the port. Bind 127.0.0.1, or "
            f"— if this deployment is a container the proxy reaches over a "
            f"private network with no published ports — set "
            f"PLATFORM_OWNER_HEADER_REQUIRES_LOOPBACK=0 and say so out loud.")


def is_admin(owner: Any) -> bool:
    """Whether this caller may see the platform-wide operations views.

    Cross-tenant visibility is a *role*, never a side effect of being
    authenticated: ``/ops/turns`` used to hand every conversation id on the
    platform — with timestamps, token counts and integrity flags — to anyone who
    could reach the port, which made this repository's own claim ("another
    owner's thread is a 404, not a filtered row") false as written.

    Two modes, and only two:

    * **Single-owner mode** (no ``OWNER_HEADER``, i.e. a laptop): the one user is
      the operator. Refusing them their own telemetry would be theatre.
    * **Multi-user mode**: the allowlist ``PLATFORM_ADMIN_OWNERS`` decides, and an
      empty allowlist means *nobody* — which is the safe way to be forgotten.
    """
    if not header_configured():
        return True
    admins = getattr(settings, "ADMIN_OWNERS", ()) or ()
    if isinstance(admins, str):  # tolerate a monkeypatched plain string
        admins = [a for a in admins.split(",") if a.strip()]
    return normalise(owner) in {normalise(a) for a in admins} and not is_anonymous(owner)


def is_anonymous(owner: str) -> bool:
    return normalise(owner) in ("", ANONYMOUS)


def local_addr(request: Optional[Any]) -> str:
    """The address this request actually **arrived on**, as the socket reports it.

    Not a configuration value and not a promise: uvicorn fills the ASGI ``server``
    scope from the accepted connection's ``sockname``, so this is the local
    address the client connected to. It is the only honest way to ask, from
    inside the process, "did this request come in over loopback?".
    """
    if request is None:
        return ""
    try:
        server = request.scope.get("server") or ()
    except Exception:  # noqa: BLE001 — a stub request must not 500 the check
        return ""
    if not server:
        return ""
    return str(server[0] or "")


def is_loopback(host: Any) -> Optional[bool]:
    """``True``/``False`` when the address can be judged, ``None`` when it cannot.

    A UNIX-socket bind reports a filesystem path and a TestClient reports the
    literal ``"testserver"`` — neither is an IP address, so neither can be
    *proven* non-loopback. This returns ``None`` there rather than guessing, and
    the caller treats "cannot judge" as "do not refuse". Only a parseable,
    demonstrably routable address fails.
    """
    text = str(host or "").strip()
    if not text:
        return None
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    try:
        return ipaddress.ip_address(text).is_loopback
    except ValueError:
        return None


def loopback_violation(request: Optional[Any]) -> Optional[str]:
    """The precondition the identity header depends on, checked against reality.

    The header may be believed only because nothing off-machine can reach this
    port without traversing the proxy that stamps it. That is a *binding*, and a
    binding is one flag away from changing: the frontend of this very platform
    was found listening on ``*:3001`` while its ``package.json`` said
    ``-H 127.0.0.1``, because the running process predated the fix.

    So when an identity header is configured, every request is asked which
    address it came in on. A request that demonstrably arrived on a routable
    address bypassed the proxy, which means the identity header it carries was
    never stripped and never verified — the exact state
    :mod:`app.identity`'s docstring calls worse than no identity at all.

    Returns a human-readable reason to refuse, or ``None`` when there is nothing
    to refuse. In single-owner mode there is no header to protect, so it is
    always ``None``.
    """
    if not header_configured():
        return None
    if not getattr(settings, "OWNER_HEADER_REQUIRES_LOOPBACK", True):
        return None    # a container: the proxy is the only route in by network
                       # policy rather than by bind address. See settings.py.
    addr = local_addr(request)
    if is_loopback(addr) is False:
        return (f"request arrived on {addr}, not loopback: the identity header "
                f"{settings.OWNER_HEADER!r} cannot be trusted on a socket the "
                f"authenticating proxy does not own. Bind the backend to "
                f"127.0.0.1 and put the authenticating proxy in front of it — "
                f"or, if the proxy is already the only route in by network "
                f"policy, set PLATFORM_OWNER_HEADER_REQUIRES_LOOPBACK=0.")
    return None
