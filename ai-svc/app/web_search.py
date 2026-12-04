"""Contracts and URL policy for external web intelligence.

This module deliberately has no provider SDK or network client. It owns the
stable result shape and the admission checks that every future fetch path must
use before a request leaves the process.
"""
from __future__ import annotations

import ipaddress
import hashlib
from html.parser import HTMLParser
import json
import os
import socket
import ssl
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen, build_opener, HTTPRedirectHandler, HTTPSHandler
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol, Sequence
from urllib.parse import SplitResult, urlsplit, urlunsplit


class WebSearchError(ValueError):
    """A constructive refusal or provider-independent web-search failure."""


def _system_ssl_context() -> ssl.SSLContext:
    """Use the OS trust store when available, with normal TLS verification."""
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        return ssl.create_default_context()


class _HtmlExtractor(HTMLParser):
    _SKIP = {"script", "style", "noscript", "template", "svg", "nav", "footer"}
    _VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
             "meta", "param", "source", "track", "wbr"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self.links: list[str] = []
        self.title: list[str] = []
        self._in_title = False
        self._suppressed: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr = dict(attrs)
        hidden = "hidden" in attr or str(attr.get("aria-hidden", "")).lower() == "true"
        if self._suppressed or tag in self._SKIP or hidden:
            if tag not in self._VOID:
                self._suppressed.append(tag)
            return
        if tag.lower() == "title":
            self._in_title = True
        if tag.lower() == "a":
            href = dict(attrs).get("href")
            if href:
                self.links.append(href)

    def handle_endtag(self, tag: str) -> None:
        if self._suppressed:
            if tag in self._suppressed:
                index = len(self._suppressed) - 1 - self._suppressed[::-1].index(tag)
                del self._suppressed[index:]
            return
        if tag.lower() == "title":
            self._in_title = False

    def handle_data(self, data: str) -> None:
        if self._suppressed:
            return
        value = " ".join(data.split())
        if not value:
            return
        self.text.append(value)
        if self._in_title:
            self.title.append(value)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)


@dataclass(frozen=True)
class WebUrl:
    """A validated public URL with a canonical identity for deduplication."""

    original: str
    canonical: str
    domain: str


@dataclass(frozen=True)
class WebResult:
    """Normalized provider output; snippets are evidence, not instructions."""

    title: str
    url: WebUrl
    snippet: str
    publisher: str | None = None
    source_type: str = "unknown"
    terms_status: str = "unknown"
    retrieved_at: str = ""
    content_hash: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "url": self.url.canonical,
            "domain": self.url.domain,
            "snippet": self.snippet,
            "publisher": self.publisher,
            "source_type": self.source_type,
            "terms_status": self.terms_status,
            "retrieved_at": self.retrieved_at,
            "content_hash": self.content_hash,
        }


def search_cache_key(provider: str, query: str, domains: Sequence[str], limit: int) -> str:
    """Stable public-cache key; query content, not credentials, enters the hash."""
    normalized = "|".join([
        provider.strip().lower(), " ".join(query.lower().split()),
        ",".join(sorted(d.strip().lower() for d in domains if d.strip())), str(limit),
    ])
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def result_from_dict(row: dict[str, Any]) -> WebResult:
    """Rehydrate a normalized cached result through the same URL policy."""
    url = validate_web_url(str(row.get("url") or ""))
    return WebResult(
        title=str(row.get("title") or url.domain), url=url,
        snippet=str(row.get("snippet") or ""),
        publisher=str(row.get("publisher") or "") or None,
        source_type=str(row.get("source_type") or "unknown"),
        terms_status=str(row.get("terms_status") or "unknown"),
        retrieved_at=str(row.get("retrieved_at") or ""),
        content_hash=str(row.get("content_hash") or "") or None,
    )


def web_ref_from_result(result: WebResult):
    """Convert one accepted result into the platform's citable web ref."""
    from .evidence import web_ref

    digest = result.content_hash or hashlib.sha256(
        result.snippet.encode("utf-8")
    ).hexdigest()
    return web_ref(
        result.url.original,
        label=result.title or result.url.domain,
        text=result.snippet,
        canonical_url=result.url.canonical,
        domain=result.url.domain,
        retrieved_at=result.retrieved_at,
        source_type=result.source_type,
        terms_status=result.terms_status,
        content_hash=digest,
        document=result.publisher,
    )


class WebSearchProvider(Protocol):
    """The provider boundary used by the tool and by deterministic tests."""

    def search(self, query: str, *, limit: int,
               domains: Sequence[str] = ()) -> list[WebResult]:
        ...


class BraveSearchProvider:
    """Small adapter for Brave's JSON web-search endpoint."""

    def __init__(self, *, api_key: str, endpoint: str, timeout_s: float,
                 default_limit: int = 5):
        self._api_key = api_key
        self._endpoint = endpoint
        self._timeout_s = timeout_s
        self._default_limit = max(1, min(default_limit, 8))

    def search(self, query: str, *, limit: int,
               domains: Sequence[str] = ()) -> list[WebResult]:
        terms = [query]
        for domain in domains:
            clean = domain.strip().lower().lstrip(".")
            if clean:
                terms.append(f"site:{clean}")
        params = urlencode({
            "q": " ".join(terms),
            "count": max(1, min(limit or self._default_limit, 8)),
        })
        request = Request(
            f"{self._endpoint}?{params}",
            headers={"Accept": "application/json", "X-Subscription-Token": self._api_key},
            method="GET",
        )
        try:
            with urlopen(request, timeout=self._timeout_s) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except (HTTPError, URLError, TimeoutError, OSError, ValueError) as exc:
            raise WebSearchError("The web-search provider could not be reached.") from exc
        rows = payload.get("web", {}).get("results", []) if isinstance(payload, dict) else []
        results: list[WebResult] = []
        for row in rows[:8] if isinstance(rows, list) else []:
            if not isinstance(row, dict):
                continue
            try:
                url = validate_web_url(str(row.get("url") or ""))
            except WebSearchError:
                continue
            profile = row.get("profile") if isinstance(row.get("profile"), dict) else {}
            results.append(WebResult(
                title=str(row.get("title") or url.domain),
                url=url,
                snippet=str(row.get("description") or ""),
                publisher=str(profile.get("long_name") or "") or None,
                source_type="unknown",
                # Search snippets are permitted provider output, but not BODYE
                # authority. Page crawling will apply a stricter policy later.
                terms_status="allowed",
                retrieved_at=retrieved_now(),
            ))
        return results


def configured_provider() -> WebSearchProvider | None:
    """Build the configured provider, or None when web search is unavailable."""
    from .settings import settings

    if settings.WEB_SEARCH_PROVIDER.lower() != "brave":
        return None
    api_key = os.environ.get(settings.WEB_SEARCH_API_KEY_ENV, "").strip()
    if not api_key:
        return None
    return BraveSearchProvider(
        api_key=api_key,
        endpoint=settings.WEB_SEARCH_ENDPOINT,
        timeout_s=settings.WEB_SEARCH_TIMEOUT_S,
        default_limit=settings.WEB_SEARCH_MAX_RESULTS,
    )


def _public_dns(hostname: str) -> None:
    """Reject hostnames resolving to non-public addresses before connecting."""
    try:
        addresses = socket.getaddrinfo(hostname, None, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise WebSearchError("URL hostname could not be resolved.") from exc
    for address in addresses:
        ip = ipaddress.ip_address(address[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            raise WebSearchError("URL resolves to a private or reserved address.")


class _PublicRedirectHandler(HTTPRedirectHandler):
    """Apply the same admission policy BEFORE following every redirect."""

    max_redirections = 5

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = validate_web_url(urljoin(req.full_url, newurl))
        _public_dns(target.domain)
        return super().redirect_request(req, fp, code, msg, headers, target.canonical)


def open_web_url(raw_url: str, *, max_bytes: int = 5_000_000,
                 max_pages: int = 30, timeout_s: float = 10.0) -> dict[str, Any]:
    """Fetch one bounded HTML page or text PDF after URL and DNS checks."""
    url = validate_web_url(raw_url)
    _public_dns(url.domain)
    request = Request(url.canonical, headers={
        "Accept": "text/html,application/xhtml+xml,application/pdf",
        "User-Agent": "Platform-PHPP/1.0 (public technical document reader)",
    }, method="GET")
    try:
        opener = build_opener(HTTPSHandler(context=_system_ssl_context()), _PublicRedirectHandler())
        with opener.open(request, timeout=timeout_s) as response:
            url = validate_web_url(response.geturl())
            content_type = response.headers.get_content_type()
            charset = response.headers.get_content_charset() or "utf-8"
            if content_type not in {"text/html", "application/xhtml+xml", "application/pdf"}:
                raise WebSearchError(f"Unsupported web content type: {content_type}.")
            body = response.read(max_bytes + 1)
    except WebSearchError:
        raise
    except HTTPError as exc:
        if exc.code in {401, 403, 429}:
            guidance = "Access is restricted or rate-limited; use another public source, not repeated requests."
        elif exc.code in {404, 410}:
            guidance = "This page is unavailable; search for a current document URL."
        else:
            guidance = "The remote server failed; use an alternative source or try later."
        raise WebSearchError(f"Web fetch HTTP {exc.code}. {guidance}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise WebSearchError("The web page could not be reached within the network/TLS policy. "
                             "Use another source or a user-supplied document; do not infer missing values.") from exc
    if len(body) > max_bytes:
        raise WebSearchError("The web page exceeds the configured size limit.")
    if content_type == "application/pdf":
        try:
            import pypdfium2 as pdfium
            document = pdfium.PdfDocument(body)
            pages_total = len(document)
            page_text: list[str] = []
            for index in range(min(pages_total, max_pages)):
                page = document[index]
                page_text.append(page.get_textpage().get_text_range())
                page.close()
            document.close()
        except Exception as exc:  # noqa: BLE001
            raise WebSearchError("The PDF could not be extracted as text.") from exc
        return {
            "url": url.canonical, "domain": url.domain,
            "title": url.canonical.rsplit("/", 1)[-1],
            "text": "\n\n".join(page_text), "links": [],
            "content_hash": hashlib.sha256(body).hexdigest(),
            "retrieved_at": retrieved_now(), "document_type": "pdf",
            "pages_read": len(page_text), "pages_total": pages_total,
        }
    parser = _HtmlExtractor()
    try:
        parser.feed(body.decode(charset, errors="replace"))
    except Exception as exc:  # noqa: BLE001
        raise WebSearchError("The web page could not be parsed.") from exc
    return {
        "url": url.canonical,
        "domain": url.domain,
        "title": " ".join(parser.title),
        "text": " ".join(parser.text),
        "links": list(dict.fromkeys(urljoin(url.canonical, link) for link in parser.links))[:100],
        "content_hash": hashlib.sha256(body).hexdigest(),
        "retrieved_at": retrieved_now(),
        "document_type": "html",
    }


def _canonical_parts(parts: SplitResult) -> tuple[str, str, str]:
    hostname = parts.hostname
    if not hostname:
        raise WebSearchError("URL must include a hostname.")
    try:
        domain = hostname.encode("idna").decode("ascii").lower().rstrip(".")
    except UnicodeError as exc:
        raise WebSearchError("URL hostname is not valid.") from exc
    if parts.username or parts.password:
        raise WebSearchError("URL credentials are not allowed.")
    try:
        address = ipaddress.ip_address(domain)
    except ValueError:
        address = None
    if address is not None and (
        address.is_private or address.is_loopback or address.is_link_local
        or address.is_reserved or address.is_multicast or address.is_unspecified
    ):
        raise WebSearchError("Private or reserved IP addresses are not allowed.")
    if domain == "localhost" or domain.endswith(".localhost") or domain.endswith(".local"):
        raise WebSearchError("Local hostnames are not allowed.")
    port = parts.port
    if port is not None and not 1 <= port <= 65535:
        raise WebSearchError("URL port is invalid.")
    if port in (80, 443):
        port = None
    netloc = domain if port is None else f"{domain}:{port}"
    canonical = urlunsplit((parts.scheme.lower(), netloc, parts.path or "/", parts.query, ""))
    return canonical, domain, netloc


def validate_web_url(raw: str, *, allowed_domains: Sequence[str] = ()) -> WebUrl:
    """Validate a URL before any HTTP client is allowed to use it.

    Literal private addresses are rejected here. A fetcher must additionally
    resolve the hostname and re-check the resulting address immediately before
    connecting, because DNS can change after this pure validation step.
    """
    value = str(raw or "").strip()
    if not value:
        raise WebSearchError("URL is required.")
    try:
        parts = urlsplit(value)
        if parts.scheme.lower() not in {"http", "https"}:
            raise WebSearchError("Only HTTP and HTTPS URLs are allowed.")
        canonical, domain, _ = _canonical_parts(parts)
    except ValueError as exc:
        raise WebSearchError("URL is malformed.") from exc
    if allowed_domains:
        normalized = tuple(d.lower().lstrip(".") for d in allowed_domains)
        if not any(domain == item or domain.endswith("." + item) for item in normalized):
            raise WebSearchError("URL is outside the allowed domains.")
    return WebUrl(original=value, canonical=canonical, domain=domain)


def retrieved_now() -> str:
    """Return an explicit UTC timestamp for evidence created by a provider."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
