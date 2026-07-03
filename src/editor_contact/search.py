import json
import os
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple
from urllib.parse import quote_plus, urlparse
from urllib.request import Request, urlopen

from .models import Source
from .core.config import DATA_DIR
from .utils import clean_text, same_domain


OFFICIAL_SEARCH_QUERIES = [
    'site:{domain} editor',
    'site:{domain} "editor in chief"',
    'site:{domain} "content director"',
    'site:{domain} "media contact"',
    'site:{domain} "press@"',
    'site:{domain} "editor@"',
    'site:{domain} submit',
    'site:{domain} "write for us"',
]

THIRD_PARTY_SEARCH_QUERIES = [
    '{domain} editor LinkedIn',
    '{domain} content director LinkedIn',
    '{domain} media contact',
    '{domain} press contact',
]

SEARCH_QUERIES = OFFICIAL_SEARCH_QUERIES + THIRD_PARTY_SEARCH_QUERIES

THIRD_PARTY_HOST_MARKERS = {
    "linkedin.com": "third_party_profile",
    "trustpilot.com": "third_party_review",
    "zoominfo.com": "third_party_directory",
    "pissedconsumer.com": "third_party_review",
    "crunchbase.com": "third_party_directory",
    "apollo.io": "third_party_directory",
    "rocketreach.co": "third_party_directory",
    "signalhire.com": "third_party_directory",
    "appstore.com": "third_party_directory",
    "play.google.com": "third_party_directory",
}

LOW_VALUE_PATH_MARKERS = (
    "/tag/",
    "/category/",
    "/search",
    "/feed",
    "/wp-json",
    "/cdn-cgi/",
)


class SearchClient:
    def __init__(self, timeout: int = 12) -> None:
        self.timeout = timeout
        self.bing_key = os.environ.get("BING_SEARCH_KEY")
        self.serper_key = os.environ.get("SERPER_API_KEY")
        self.cache_enabled = os.environ.get("EDITOR_CONTACT_NO_SEARCH_CACHE", "").lower() not in {"1", "true", "yes"}
        self.cache_path = Path(os.environ.get("EDITOR_CONTACT_SEARCH_CACHE", DATA_DIR / "search_cache.jsonl"))
        self._cache: Dict[str, List[Source]] = {}
        self._cache_loaded = False
        self.stats = {
            "provider": self._provider_name(),
            "queries": 0,
            "cache_hits": 0,
            "cache_misses": 0,
            "results": 0,
        }

    def search(self, domain: str, max_results: int = 20) -> List[Source]:
        official_results: List[Source] = []
        third_party_results: List[Source] = []
        official_limit = max(6, max_results)
        third_party_limit = max(4, max_results // 2)
        for query_template in OFFICIAL_SEARCH_QUERIES:
            if len(official_results) >= official_limit:
                break
            query = query_template.format(domain=domain)
            for source in self._search_one(query):
                official_results.append(self.classify_source(source, domain))
                if len(official_results) >= official_limit:
                    break

        if self._has_strong_official_signal(official_results):
            results = self._dedupe(official_results)[:max_results]
            self.stats["results"] = len(results)
            return results

        for query_template in THIRD_PARTY_SEARCH_QUERIES:
            if len(third_party_results) >= third_party_limit:
                break
            query = query_template.format(domain=domain)
            for source in self._search_one(query):
                third_party_results.append(self.classify_source(source, domain))
                if len(third_party_results) >= third_party_limit:
                    break
        results = self._dedupe(official_results + third_party_results)
        self.stats["results"] = len(results)
        return results

    def split_candidates(self, domain: str, sources: Iterable[Source]) -> Tuple[List[Source], List[Source]]:
        official = []
        weak = []
        for source in sources:
            classified = self.classify_source(source, domain)
            if classified.source_type == "official_search_result" and not self._is_low_value_url(classified.url):
                official.append(classified)
            else:
                weak.append(classified)
        return self._dedupe(official), self._dedupe(weak)

    def classify_source(self, source: Source, domain: str) -> Source:
        source.source_type = self._source_type(source.url, domain)
        return source

    def _search_one(self, query: str) -> List[Source]:
        self.stats["queries"] += 1
        cache_key = self._cache_key(query)
        cached = self._cache_get(cache_key)
        if cached is not None:
            self.stats["cache_hits"] += 1
            return cached
        self.stats["cache_misses"] += 1
        if self.bing_key:
            results = self._bing(query)
        elif self.serper_key:
            results = self._serper(query)
        else:
            results = self._duckduckgo_html(query)
        self._cache_put(cache_key, results)
        return results

    def _bing(self, query: str) -> List[Source]:
        url = "https://api.bing.microsoft.com/v7.0/search?q=" + quote_plus(query)
        data = self._json_request(url, {"Ocp-Apim-Subscription-Key": self.bing_key or ""})
        items = data.get("webPages", {}).get("value", []) if data else []
        return [
            Source(
                url=item.get("url", ""),
                title=item.get("name", ""),
                source_type="search",
                matched_terms=[query],
                snippet=clean_text(item.get("snippet", "")),
            )
            for item in items
            if item.get("url")
        ]

    def _serper(self, query: str) -> List[Source]:
        body = json.dumps({"q": query, "num": 10}).encode("utf-8")
        request = Request(
            "https://google.serper.dev/search",
            data=body,
            headers={
                "X-API-KEY": self.serper_key or "",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                data = json.loads(response.read().decode("utf-8", errors="replace"))
        except OSError:
            return []
        items = data.get("organic", [])
        return [
            Source(
                url=item.get("link", ""),
                title=item.get("title", ""),
                source_type="search",
                matched_terms=[query],
                snippet=clean_text(item.get("snippet", "")),
            )
            for item in items
            if item.get("link")
        ]

    def _duckduckgo_html(self, query: str) -> List[Source]:
        url = "https://duckduckgo.com/html/?q=" + quote_plus(query)
        request = Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; EditorContactFinder/0.1)",
                "Accept": "text/html,*/*;q=0.8",
            },
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                html = response.read(800_000).decode("utf-8", errors="replace")
        except OSError:
            return []
        return self._parse_duckduckgo(html, query)

    def _parse_duckduckgo(self, html: str, query: str) -> List[Source]:
        import re
        from html import unescape
        from urllib.parse import parse_qs, unquote, urlparse

        results = []
        pattern = re.compile(
            r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>',
            re.IGNORECASE | re.DOTALL,
        )
        snippets = re.findall(
            r'<a[^>]+class="result__snippet"[^>]*>(.*?)</a>|<div[^>]+class="result__snippet"[^>]*>(.*?)</div>',
            html,
            re.IGNORECASE | re.DOTALL,
        )
        flat_snippets = [self._strip_tags(a or b) for a, b in snippets]
        for idx, match in enumerate(pattern.findall(html)):
            raw_url, raw_title = match
            parsed = urlparse(unescape(raw_url))
            target = unescape(raw_url)
            if parsed.netloc.endswith("duckduckgo.com"):
                params = parse_qs(parsed.query)
                target = unquote(params.get("uddg", [target])[0])
            title = self._strip_tags(raw_title)
            snippet = flat_snippets[idx] if idx < len(flat_snippets) else ""
            results.append(
                Source(
                    url=target,
                    title=title,
                    source_type="search",
                    matched_terms=[query],
                    snippet=snippet,
                )
            )
        return results

    def _json_request(self, url: str, headers: Dict[str, str]) -> Dict[str, object]:
        request = Request(url, headers=headers)
        try:
            with urlopen(request, timeout=self.timeout) as response:
                return json.loads(response.read().decode("utf-8", errors="replace"))
        except OSError:
            return {}

    def _strip_tags(self, html: str) -> str:
        import re

        text = re.sub(r"<[^>]+>", " ", html)
        return clean_text(text)

    def _source_type(self, url: str, domain: str = "") -> str:
        lowered = url.lower()
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        if url.lower().endswith(".pdf"):
            return "pdf"
        if domain and same_domain(url, domain):
            return "official_search_result"
        for marker, source_type in THIRD_PARTY_HOST_MARKERS.items():
            if marker in lowered:
                return source_type
        if host.endswith(".gov") or host.endswith(".edu"):
            return "third_party_directory"
        return "search"

    def _is_low_value_url(self, url: str) -> bool:
        parsed = urlparse(url)
        lowered_path = parsed.path.lower()
        return any(marker in lowered_path for marker in LOW_VALUE_PATH_MARKERS)

    def _has_strong_official_signal(self, sources: Iterable[Source]) -> bool:
        for source in sources:
            text = f"{source.title} {source.snippet}".lower()
            if source.source_type == "official_search_result" and any(
                signal in text
                for signal in ["editor@", "press@", "media contact", "editor in chief", "managing editor"]
            ):
                return True
        return False

    def _dedupe(self, sources: Iterable[Source]) -> List[Source]:
        seen = set()
        output = []
        for source in sources:
            if not source.url or source.url in seen:
                continue
            seen.add(source.url)
            output.append(source)
        return output

    def _provider_name(self) -> str:
        if self.bing_key:
            return "bing"
        if self.serper_key:
            return "serper"
        return "duckduckgo_html"

    def _cache_key(self, query: str) -> str:
        return f"{self._provider_name()}::{query}"

    def _load_cache(self) -> None:
        if self._cache_loaded or not self.cache_enabled:
            return
        self._cache_loaded = True
        if not self.cache_path.exists():
            return
        try:
            for line in self.cache_path.read_text("utf-8").splitlines():
                if not line.strip():
                    continue
                record = json.loads(line)
                key = record.get("key")
                sources = record.get("sources", [])
                if key:
                    self._cache[key] = [Source(**source) for source in sources]
        except (OSError, json.JSONDecodeError, TypeError):
            self._cache = {}

    def _cache_get(self, key: str) -> Optional[List[Source]]:
        if not self.cache_enabled:
            return None
        self._load_cache()
        cached = self._cache.get(key)
        if cached is None:
            return None
        return [Source(**source.__dict__) for source in cached]

    def _cache_put(self, key: str, sources: List[Source]) -> None:
        if not self.cache_enabled:
            return
        self._load_cache()
        self._cache[key] = [Source(**source.__dict__) for source in sources]
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            record = {
                "key": key,
                "cached_at": int(time.time()),
                "sources": [source.__dict__ for source in sources],
            }
            with self.cache_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass
