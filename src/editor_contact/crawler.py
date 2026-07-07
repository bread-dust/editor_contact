import gzip
import socket
import time
import xml.etree.ElementTree as ET
import zlib
from dataclasses import dataclass
from typing import List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser
from urllib.request import Request, urlopen

from .anti_bot import (
    RATE_LIMIT_COOLDOWN,
    RETRYABLE_STATUS_CODES,
    cooldown_remaining,
    headers_for_request,
    is_block_page,
    parse_retry_after,
    set_cooldown,
)
from .ai import AIClient, classify_nav_links
from .browser import BrowserUnavailable, PlaywrightFetcher
from .core.config import (
    CRAWL_CONTACT_PATHS_FALLBACK,
    CRAWL_CONTACT_PATHS_PRIMARY,
    PAGE_PRIORITY_KEYWORDS,
    SITEMAP_FALLBACK_PATHS,
)
from .models import Page
from .utils import SimpleHTMLTextExtractor, root_urls, same_domain, unique_preserve_order


PRIORITY_PATHS = CRAWL_CONTACT_PATHS_PRIMARY + CRAWL_CONTACT_PATHS_FALLBACK
SITEMAP_PATHS = SITEMAP_FALLBACK_PATHS

LINK_KEYWORDS = sorted({keyword for keywords in PAGE_PRIORITY_KEYWORDS.values() for keyword in keywords})


@dataclass
class CrawlConfig:
    timeout: int = 12
    max_pages: int = 35
    max_retries: int = 3
    sitemap_fetch_limit: int = 8
    sitemap_url_limit: int = 120
    respect_robots: bool = True
    browser_fallback: bool = True
    ai_nav: bool = False
    ai_base_url: str = ""
    ai_api_key: str = ""
    ai_model: str = "gpt-4.1-mini"
    ai_timeout: int = 30


class Crawler:
    def __init__(self, config: Optional[CrawlConfig] = None) -> None:
        self.config = config or CrawlConfig()
        self._browser: Optional[PlaywrightFetcher] = None
        self._ai_client: Optional[AIClient] = None

    def crawl(self, domain: str) -> List[Page]:
        pages: List[Page] = []
        robot_parser, sitemap_urls = self._fetch_robots(domain)
        queue = self._seed_urls(domain, sitemap_urls)
        visited = set()
        referer = None

        while queue and len(pages) < self.config.max_pages:
            url = queue.pop(0)
            normalized = self._normalize_visit_url(url)
            if normalized in visited:
                continue
            visited.add(normalized)

            if self.config.respect_robots and not self._allowed_by_robots(robot_parser, url):
                pages.append(Page(url, 0, url, "", "", error="Blocked by robots.txt"))
                continue

            page = self.fetch(url, referer=referer)
            if page:
                pages.append(page)
                if page.rate_limited:
                    break
                if page.html and not page.blocked_reason:
                    referer = page.final_url or page.url
                for link in self.discover_links(page, domain):
                    link_key = self._normalize_visit_url(link)
                    if link_key not in visited and link not in queue:
                        queue.append(link)

        return pages

    def close(self) -> None:
        if self._browser is not None:
            self._browser.close()
            self._browser = None

    def fetch(self, url: str, referer: Optional[str] = None) -> Optional[Page]:
        if cooldown_remaining(url) > 0:
            return Page(
                url,
                429,
                url,
                "",
                "",
                error="Domain is in 429 cooldown",
                blocked_reason="rate_limited",
                rate_limited=True,
            )

        last_error = None
        for attempt in range(self.config.max_retries):
            try:
                page = self._fetch_once(url, referer=referer)
                return self._maybe_browser_fallback(page, referer=referer)
            except HTTPError as exc:
                page = self._page_from_http_error(url, exc)
                if page.rate_limited:
                    return page
                if exc.code in RETRYABLE_STATUS_CODES and attempt < self.config.max_retries - 1:
                    time.sleep(2 ** (attempt + 1))
                    continue
                return self._maybe_browser_fallback(page, referer=referer)
            except (URLError, TimeoutError, socket.timeout, OSError) as exc:
                last_error = exc
                if attempt < self.config.max_retries - 1:
                    time.sleep(2 ** (attempt + 1))
                    continue
        page = Page(url, 0, url, "", "", error=str(last_error) if last_error else "Fetch failed")
        return self._maybe_browser_fallback(page, referer=referer)

    def _maybe_browser_fallback(self, page: Page, referer: Optional[str] = None) -> Page:
        if not self._should_browser_fallback(page):
            return page
        browser = self._get_browser()
        if browser is None:
            note = "Playwright fallback unavailable"
            if self._browser and self._browser.last_error:
                note += f": {self._browser.last_error}"
            page.error = f"{page.error}; {note}" if page.error else note
            return page
        try:
            browser_page = browser.fetch(page.final_url or page.url, referer=referer)
        except BrowserUnavailable as exc:
            page.error = f"{page.error}; Playwright fallback unavailable: {exc}" if page.error else f"Playwright fallback unavailable: {exc}"
            return page
        if browser_page.rate_limited:
            return browser_page
        if browser_page.html and not browser_page.blocked_reason:
            return browser_page
        if browser_page.html and page.blocked_reason:
            return browser_page
        return page

    def _should_browser_fallback(self, page: Page) -> bool:
        if not self.config.browser_fallback:
            return False
        if page.rate_limited:
            return False
        if page.fetch_method == "playwright":
            return False
        if page.blocked_reason and page.blocked_reason != "rate_limited":
            return True
        if page.status in {401, 402, 403, 406, 409, 503}:
            return True
        if page.status == 0 and page.error:
            return True
        return bool(not page.html and page.status in {0, 200})

    def _get_browser(self) -> Optional[PlaywrightFetcher]:
        if self._browser is None:
            self._browser = PlaywrightFetcher(timeout=self.config.timeout)
        if not self._browser.available:
            return None
        return self._browser

    def _fetch_once(self, url: str, referer: Optional[str] = None) -> Page:
        request = Request(url, headers=headers_for_request(referer))
        with urlopen(request, timeout=self.config.timeout) as response:
            raw = response.read(2_500_000)
            headers = dict(response.headers.items())
            raw = self._decode_content(raw, headers)
            content_type = headers.get("Content-Type", "")
            if "text" not in content_type and "html" not in content_type and "xml" not in content_type:
                return Page(url, response.status, response.url, "", "", headers=headers)
            html = raw.decode(self._encoding_from_headers(headers), errors="replace")
            parser = SimpleHTMLTextExtractor()
            parser.feed(html)
            blocked, reason = is_block_page(html, response.status)
            return Page(
                url=url,
                status=response.status,
                final_url=response.url,
                html=html,
                text=parser.text,
                title=parser.title,
                headers=headers,
                blocked_reason=reason if blocked else None,
            )

    def _page_from_http_error(self, url: str, exc: HTTPError) -> Page:
        raw = b""
        headers = dict(exc.headers.items()) if exc.headers else {}
        try:
            raw = exc.read(800_000)
            raw = self._decode_content(raw, headers)
        except OSError:
            raw = b""
        html = raw.decode(self._encoding_from_headers(headers), errors="replace") if raw else ""
        parser = SimpleHTMLTextExtractor()
        if html:
            parser.feed(html)
        rate_limited = exc.code == 429
        if rate_limited:
            retry_after = parse_retry_after(headers.get("Retry-After"))
            set_cooldown(url, retry_after or RATE_LIMIT_COOLDOWN)
        blocked, reason = is_block_page(html, exc.code)
        return Page(
            url=url,
            status=exc.code,
            final_url=exc.url or url,
            html=html,
            text=parser.text,
            title=parser.title,
            headers=headers,
            error=str(exc),
            blocked_reason="rate_limited" if rate_limited else (reason if blocked else None),
            rate_limited=rate_limited,
        )

    def discover_links(self, page: Page, domain: str) -> List[str]:
        if not page.html:
            return []
        parser = SimpleHTMLTextExtractor()
        parser.feed(page.html)
        links = []
        for href in parser.links:
            if href.startswith(("mailto:", "tel:", "javascript:")):
                continue
            absolute = urljoin(page.final_url or page.url, href)
            parsed = urlparse(absolute)
            if parsed.scheme not in {"http", "https"}:
                continue
            if not same_domain(absolute, domain):
                continue
            lowered = parsed.path.lower()
            if any(keyword in lowered for keyword in LINK_KEYWORDS):
                links.append(absolute.split("#", 1)[0])
        if self.config.ai_nav and len(links) < 3:
            links.extend(self._ai_discover_links(page, domain))
        return unique_preserve_order(links)

    def _ai_discover_links(self, page: Page, domain: str) -> List[str]:
        client = self._get_ai_client()
        if client is None:
            return []
        return classify_nav_links(domain, page.html, page.final_url or page.url, client)

    def _get_ai_client(self) -> Optional[AIClient]:
        if self._ai_client is None:
            self._ai_client = AIClient(
                api_key=self.config.ai_api_key,
                base_url=self.config.ai_base_url,
                model=self.config.ai_model,
                timeout=self.config.ai_timeout,
            )
        if not self._ai_client.available:
            return None
        return self._ai_client

    def _seed_urls(self, domain: str, sitemap_urls: Optional[List[str]] = None) -> List[str]:
        urls = []
        for root in root_urls(domain):
            urls.append(root)
            base = root.rstrip("/")
            for path in PRIORITY_PATHS:
                urls.append(base + path)
        for sitemap_url in sitemap_urls or []:
            if same_domain(sitemap_url, domain) and self._url_has_priority(sitemap_url):
                urls.append(sitemap_url)
        return unique_preserve_order(urls)

    def _fetch_robots(self, domain: str) -> Tuple[Optional[RobotFileParser], List[str]]:
        robots_url = f"https://{domain}/robots.txt"
        parser = None
        sitemap_urls = []
        try:
            request = Request(robots_url, headers=headers_for_request())
            with urlopen(request, timeout=self.config.timeout) as response:
                if response.status != 200:
                    return None, self._parse_sitemaps(self._discover_sitemaps(domain), domain)
                raw = self._decode_content(response.read(500_000), dict(response.headers.items()))
                text = raw.decode(self._encoding_from_headers(response.headers), errors="replace")
        except (HTTPError, URLError, TimeoutError, socket.timeout, OSError):
            return None, self._parse_sitemaps(self._discover_sitemaps(domain), domain)

        parser = RobotFileParser()
        parser.set_url(robots_url)
        parser.parse(text.splitlines())
        for line in text.splitlines():
            stripped = line.strip()
            if stripped.lower().startswith("sitemap:"):
                sitemap_url = stripped.split(":", 1)[1].strip()
                if sitemap_url:
                    sitemap_urls.append(sitemap_url)
        if not sitemap_urls:
            sitemap_urls = self._discover_sitemaps(domain)
        return parser, self._parse_sitemaps(sitemap_urls, domain)

    def _discover_sitemaps(self, domain: str) -> List[str]:
        found = []
        base = f"https://{domain}"
        for path in SITEMAP_PATHS:
            url = base + path
            try:
                request = Request(url, headers=headers_for_request())
                with urlopen(request, timeout=self.config.timeout) as response:
                    if response.status == 200:
                        content_type = response.headers.get("Content-Type", "")
                        if "xml" in content_type or "text" in content_type:
                            found.append(url)
            except (HTTPError, URLError, TimeoutError, socket.timeout, OSError):
                continue
            if found:
                break
        return found

    def _parse_sitemaps(self, sitemap_urls: List[str], domain: str) -> List[str]:
        pages = []
        seen_sitemaps = set()
        for sitemap_url in sitemap_urls[: self.config.sitemap_fetch_limit]:
            pages.extend(self._parse_sitemap(sitemap_url, domain, seen_sitemaps, depth=0))
            if len(pages) >= self.config.sitemap_url_limit:
                break
        prioritized = [url for url in unique_preserve_order(pages) if self._url_has_priority(url)]
        return prioritized[: self.config.sitemap_url_limit]

    def _parse_sitemap(self, url: str, domain: str, seen_sitemaps: set, depth: int) -> List[str]:
        if depth > 2 or url in seen_sitemaps or len(seen_sitemaps) >= self.config.sitemap_fetch_limit:
            return []
        seen_sitemaps.add(url)
        try:
            request = Request(url, headers=headers_for_request())
            with urlopen(request, timeout=self.config.timeout) as response:
                if response.status != 200:
                    return []
                headers = dict(response.headers.items())
                raw = self._decode_content(response.read(1_500_000), headers)
                content = raw.decode(self._encoding_from_headers(headers), errors="replace").strip()
                base = response.url or url
        except (HTTPError, URLError, TimeoutError, socket.timeout, OSError):
            return []

        if not content.startswith("<"):
            return [
                urljoin(base, line.strip())
                for line in content.splitlines()
                if line.strip().startswith("http") and same_domain(line.strip(), domain)
            ]

        try:
            root = ET.fromstring(content)
        except ET.ParseError:
            return []

        tag = root.tag.split("}")[-1] if "}" in root.tag else root.tag
        locs = [
            elem.text.strip()
            for elem in root.iter()
            if elem.tag.split("}")[-1] == "loc" and elem.text and elem.text.strip()
        ]
        if tag == "sitemapindex":
            out = []
            for loc in locs:
                out.extend(self._parse_sitemap(urljoin(base, loc), domain, seen_sitemaps, depth + 1))
                if len(out) >= self.config.sitemap_url_limit:
                    break
            return out
        return [
            urljoin(base, loc)
            for loc in locs
            if same_domain(urljoin(base, loc), domain)
        ]

    def _allowed_by_robots(self, parser: Optional[RobotFileParser], url: str) -> bool:
        if parser is None:
            return True
        return parser.can_fetch(headers_for_request()["User-Agent"], url)

    def _url_has_priority(self, url: str) -> bool:
        path = urlparse(url).path.lower()
        return any(keyword in path for keyword in LINK_KEYWORDS)

    def _normalize_visit_url(self, url: str) -> Tuple[str, str, str]:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        if host.startswith("www."):
            host = host[4:]
        path = parsed.path.rstrip("/") or "/"
        return parsed.scheme, host, path

    def _encoding_from_headers(self, headers) -> str:
        content_type = headers.get("Content-Type", "")
        for part in content_type.split(";"):
            part = part.strip()
            if part.lower().startswith("charset="):
                return part.split("=", 1)[1]
        return "utf-8"

    def _decode_content(self, raw: bytes, headers) -> bytes:
        encoding = headers.get("Content-Encoding", "").lower()
        if "gzip" in encoding:
            return gzip.decompress(raw)
        if "deflate" in encoding:
            try:
                return zlib.decompress(raw)
            except zlib.error:
                return zlib.decompress(raw, -zlib.MAX_WBITS)
        return raw
