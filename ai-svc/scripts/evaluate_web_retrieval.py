"""Live web-knowledge acceptance and lexical-vs-hybrid comparison.

Run from ai-svc with the Brave key in .env. It writes no secrets and stores only
candidate source text in the normal local knowledge database.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import web_knowledge, web_search
from app.settings import REPO_DIR

GOLD = REPO_DIR / "data" / "web_search_gold.json"
OWNER = "web-eval"


def lexical(rows: list[dict], query: str, limit: int = 6) -> list[dict]:
    terms = [term.lower() for term in query.split() if len(term) > 2]
    ranked = []
    for row in rows:
        haystack = f"{row['title']} {row['domain']} {row['text']}".lower()
        score = sum(haystack.count(term) for term in terms)
        ranked.append((score, row))
    ranked.sort(key=lambda item: item[0], reverse=True)
    return [row for score, row in ranked[:limit] if score]


def domain_base(value: str) -> str:
    value = value.lower().removeprefix("www.")
    return value


def main() -> int:
    provider = web_search.configured_provider()
    if provider is None:
        print("provider_not_configured")
        return 2
    gold = json.loads(GOLD.read_text(encoding="utf-8"))
    web_knowledge.init_db()
    all_rows: list[dict] = []
    for case in gold:
        for raw_url in case["source_urls"]:
            url = web_search.validate_web_url(raw_url)
            try:
                page = web_search.open_web_url(url.canonical)
            except web_search.WebSearchError as exc:
                print("source_failed", raw_url, str(exc))
                continue
            web_knowledge.save_source(
                owner=OWNER, scope="owner", status="candidate", project_id=None,
                url=url.original, canonical_url=url.canonical, domain=url.domain,
                title=page.get("title") or url.domain,
                source_type=page.get("document_type", "web_page"),
                terms_status="allowed", text=page.get("text") or "",
            )
        rows = web_knowledge.search(owner=OWNER, project_id=None, query=case["query"], limit=6)
        lex = lexical(rows, case["query"])
        hybrid_domains = [r["domain"] for r in rows]
        lexical_domains = [r["domain"] for r in lex]
        expected = {domain_base(domain) for domain in case["expected_domains"]}
        hybrid_hits = len(expected.intersection({domain_base(d) for d in hybrid_domains}))
        lexical_hits = len(expected.intersection({domain_base(d) for d in lexical_domains}))
        print(json.dumps({
            "id": case["id"], "expected": sorted(expected),
            "lexical_top": lexical_domains, "hybrid_top": hybrid_domains,
            "lexical_hits": lexical_hits, "hybrid_hits": hybrid_hits,
        }, ensure_ascii=True))
        all_rows.extend(rows)
    if not all_rows:
        print("no_sources_extracted")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
