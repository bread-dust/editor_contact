import logging
import time
from typing import List

from .ai import AIClient, review_contact_result
from .core.config import AppConfig
from .crawler import CrawlConfig, Crawler
from .extractor import Extractor
from .models import ContactResult, PipelineEvent
from .search import SearchClient
from .utils import normalize_domain

logger = logging.getLogger(__name__)


class PipelineStage:
    NORMALIZE = "normalize"
    OFFICIAL_CRAWL = "official_crawl"
    OFFICIAL_EXTRACT = "official_extract"
    SEARCH_SUPPLEMENT = "search_supplement"
    SEARCH_OFFICIAL_RECRAWL = "search_official_recrawl"
    AI_REVIEW = "ai_review"
    FINALIZE = "finalize"


class ContactResearchPipeline:
    def __init__(self, config: AppConfig) -> None:
        self.config = config
        self.extractor = Extractor()

    def run(self, domain_or_url: str) -> ContactResult:
        events: List[PipelineEvent] = []
        domain = self._normalize(domain_or_url, events)
        result = ContactResult(domain=domain, pipeline_events=events)

        pages = self._crawl_official(domain, events)
        result = self._extract_official(domain, pages, events)
        result.pipeline_events = events

        self._merge_search(result, events)

        self._finalize(result, events)
        return result

    def _normalize(self, domain_or_url: str, events: List[PipelineEvent]) -> str:
        started = time.time()
        domain = normalize_domain(domain_or_url)
        self._event(events, PipelineStage.NORMALIZE, "ok", started, f"domain={domain}")
        return domain

    def _crawl_official(self, domain: str, events: List[PipelineEvent]):
        started = time.time()
        crawler = Crawler(
            CrawlConfig(
                timeout=self.config.timeout,
                max_pages=self.config.max_pages,
                max_retries=self.config.max_retries,
                sitemap_fetch_limit=self.config.sitemap_fetch_limit,
                sitemap_url_limit=self.config.sitemap_url_limit,
                respect_robots=self.config.respect_robots,
                browser_fallback=self.config.browser_fallback,
                ai_nav=self.config.ai_nav,
                ai_base_url=self.config.ai_base_url,
                ai_api_key=self.config.ai_api_key,
                ai_model=self.config.ai_model,
                ai_timeout=self.config.ai_timeout,
            )
        )
        try:
            pages = crawler.crawl(domain)
        finally:
            crawler.close()
        blocked = sum(1 for page in pages if page.blocked_reason)
        fetched = sum(1 for page in pages if page.html and not page.blocked_reason)
        browser_pages = sum(1 for page in pages if page.fetch_method == "playwright")
        status = "blocked" if pages and blocked == len(pages) else "ok"
        self._event(
            events,
            PipelineStage.OFFICIAL_CRAWL,
            status,
            started,
            f"pages={len(pages)} fetched={fetched} blocked={blocked} browser={browser_pages}",
        )
        logger.info(
            "Official crawl finished for %s: pages=%d fetched=%d blocked=%d browser=%d",
            domain,
            len(pages),
            fetched,
            blocked,
            browser_pages,
        )
        return pages

    def _extract_official(self, domain: str, pages, events: List[PipelineEvent]) -> ContactResult:
        started = time.time()
        result = self.extractor.analyze_pages(domain, pages)
        self._event(
            events,
            PipelineStage.OFFICIAL_EXTRACT,
            "ok",
            started,
            (
                f"editorial_emails={len(result.editorial_emails)} "
                f"person_emails={len(result.person_emails)} people={len(result.people)}"
            ),
        )
        return result

    def _merge_search(self, result: ContactResult, events: List[PipelineEvent]) -> None:
        started = time.time()
        client = SearchClient(timeout=self.config.timeout)
        clues = client.search(result.domain, max_results=self.config.max_search_results)
        official_candidates, weak_clues = client.split_candidates(result.domain, clues)
        linkedin_candidates = sum(1 for clue in weak_clues if "linkedin.com" in clue.url.lower())
        recrawled_pages = self._crawl_search_official_candidates(result.domain, official_candidates, events)
        if recrawled_pages:
            recrawled_result = self.extractor.analyze_pages(result.domain, recrawled_pages)
            self.extractor.merge_result(result, recrawled_result)
        self.extractor.merge_search_clues(result, weak_clues)
        self._event(
            events,
            PipelineStage.SEARCH_SUPPLEMENT,
            "ok",
            started,
            (
                f"provider={client.stats['provider']} queries={client.stats['queries']} "
                f"cache_hits={client.stats['cache_hits']} cache_misses={client.stats['cache_misses']} "
                f"clues={len(clues)} official_candidates={len(official_candidates)} "
                f"weak_clues={len(weak_clues)} linkedin_candidates={linkedin_candidates}"
            ),
        )

    def _crawl_search_official_candidates(self, domain: str, candidates, events: List[PipelineEvent]):
        started = time.time()
        if not candidates:
            self._event(events, PipelineStage.SEARCH_OFFICIAL_RECRAWL, "skipped", started, "candidates=0")
            return []
        crawler = Crawler(
            CrawlConfig(
                timeout=self.config.timeout,
                max_pages=min(len(candidates), 8),
                max_retries=self.config.max_retries,
                respect_robots=self.config.respect_robots,
                browser_fallback=self.config.browser_fallback,
                ai_nav=False,
            )
        )
        pages = []
        try:
            referer = f"https://{domain}"
            seen = set()
            for candidate in candidates[:8]:
                if candidate.url in seen:
                    continue
                seen.add(candidate.url)
                page = crawler.fetch(candidate.url, referer=referer)
                if page:
                    pages.append(page)
                    if page.html and not page.blocked_reason:
                        referer = page.final_url or page.url
                    if page.rate_limited:
                        break
        finally:
            crawler.close()
        fetched = sum(1 for page in pages if page.html and not page.blocked_reason)
        blocked = sum(1 for page in pages if page.blocked_reason)
        browser_pages = sum(1 for page in pages if page.fetch_method == "playwright")
        self._event(
            events,
            PipelineStage.SEARCH_OFFICIAL_RECRAWL,
            "ok",
            started,
            f"candidates={len(candidates)} pages={len(pages)} fetched={fetched} blocked={blocked} browser={browser_pages}",
        )
        return pages

    def _finalize(self, result: ContactResult, events: List[PipelineEvent]) -> None:
        started = time.time()
        if not result.sources and not result.editorial_emails and not result.person_emails:
            result.notes.append("No confirmed public editorial or PR contact found.")
        if self.config.ai_review:
            self._review_with_ai(result, events)
        self._event(events, PipelineStage.FINALIZE, result.confidence.lower(), started, f"confidence={result.confidence}")

    def _review_with_ai(self, result: ContactResult, events: List[PipelineEvent]) -> None:
        started = time.time()
        client = AIClient(
            api_key=self.config.ai_api_key,
            base_url=self.config.ai_base_url,
            model=self.config.ai_model,
            timeout=self.config.ai_timeout,
        )
        if not client.available:
            self._event(events, PipelineStage.AI_REVIEW, "skipped", started, "not_configured")
            return
        review = review_contact_result(result, client)
        if review:
            result.ai_review = review
            self._event(events, PipelineStage.AI_REVIEW, "ok", started, f"type={review.get('best_contact_type')}")
        else:
            self._event(events, PipelineStage.AI_REVIEW, "failed", started, "no_valid_review")

    def _event(
        self,
        events: List[PipelineEvent],
        stage: str,
        status: str,
        started: float,
        message: str = "",
    ) -> None:
        events.append(
            PipelineEvent(
                stage=stage,
                status=status,
                duration_ms=int((time.time() - started) * 1000),
                message=message,
            )
        )
