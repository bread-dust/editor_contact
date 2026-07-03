import logging
from typing import Optional

from .anti_bot import (
    CRAWL_USER_AGENT,
    RATE_LIMIT_COOLDOWN,
    cooldown_remaining,
    headers_for_request,
    is_block_page,
    parse_retry_after,
    set_cooldown,
)
from .models import Page
from .utils import SimpleHTMLTextExtractor

logger = logging.getLogger(__name__)


BLOCKED_RESOURCE_TYPES = {"image", "media", "font", "stylesheet"}
BLOCKED_RESOURCE_DOMAINS = {
    "doubleclick.net",
    "googlesyndication.com",
    "googleadservices.com",
    "google-analytics.com",
    "googletagmanager.com",
    "facebook.net",
    "analytics.tiktok.com",
    "amazon-adsystem.com",
}


class BrowserUnavailable(RuntimeError):
    pass


class PlaywrightFetcher:
    """Optional Playwright renderer used only as a fallback.

    This keeps the default HTTP crawler lightweight while allowing the tool to
    render JS-heavy contact/about pages when Playwright is installed.
    """

    def __init__(self, timeout: int = 12) -> None:
        self.timeout = timeout
        self._pw = None
        self._browser = None
        self._context = None
        self._available: Optional[bool] = None
        self.last_error: Optional[str] = None

    @property
    def available(self) -> bool:
        if self._available is None:
            try:
                self._ensure_context()
                self._available = True
            except Exception as exc:
                self.last_error = str(exc)
                self._available = False
                self.close()
                logger.info("Playwright unavailable: %s", exc)
        return bool(self._available)

    def fetch(self, url: str, referer: Optional[str] = None) -> Page:
        if cooldown_remaining(url) > 0:
            return Page(
                url=url,
                status=429,
                final_url=url,
                html="",
                text="",
                error="Domain is in 429 cooldown",
                blocked_reason="rate_limited",
                rate_limited=True,
                fetch_method="playwright",
            )

        try:
            context = self._ensure_context()
        except Exception as exc:
            self.last_error = str(exc)
            raise BrowserUnavailable(str(exc)) from exc

        page = None
        try:
            page = context.new_page()
            goto_kwargs = {
                "timeout": self.timeout * 1000,
                "wait_until": "domcontentloaded",
            }
            if referer:
                goto_kwargs["referer"] = referer
            response = page.goto(url, **goto_kwargs)
            try:
                page.wait_for_load_state("networkidle", timeout=min(3000, self.timeout * 1000))
            except Exception:
                pass
            html = page.content() or ""
            status = response.status if response else 0
            headers = response.headers if response else {}
            rate_limited = status == 429
            if rate_limited:
                retry_after = parse_retry_after(headers.get("retry-after"))
                set_cooldown(page.url or url, retry_after or RATE_LIMIT_COOLDOWN)

            parser = SimpleHTMLTextExtractor()
            parser.feed(html)
            blocked, reason = is_block_page(html, status)
            return Page(
                url=url,
                status=status,
                final_url=page.url or url,
                html=html,
                text=parser.text,
                title=parser.title,
                headers=dict(headers),
                blocked_reason="rate_limited" if rate_limited else (reason if blocked else None),
                rate_limited=rate_limited,
                fetch_method="playwright",
            )
        except Exception as exc:
            self.last_error = str(exc)
            logger.warning("Playwright fetch failed for %s: %s", url, exc)
            return Page(
                url=url,
                status=0,
                final_url=url,
                html="",
                text="",
                error=str(exc),
                fetch_method="playwright",
            )
        finally:
            if page is not None:
                try:
                    page.close()
                except Exception:
                    pass

    def close(self) -> None:
        if self._context is not None:
            try:
                self._context.close()
            except Exception:
                pass
            self._context = None
        if self._browser is not None:
            try:
                self._browser.close()
            except Exception:
                pass
            self._browser = None
        if self._pw is not None:
            try:
                self._pw.stop()
            except Exception:
                pass
            self._pw = None

    def _ensure_context(self):
        if self._context is not None:
            return self._context
        try:
            from playwright.sync_api import sync_playwright
        except Exception as exc:
            raise BrowserUnavailable(
                "Playwright is not installed. Install with: python3 -m pip install playwright && python3 -m playwright install chromium"
            ) from exc

        self._pw = sync_playwright().start()
        self._browser = self._pw.chromium.launch(
            headless=True,
            args=[
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )
        self._context = self._browser.new_context(
            user_agent=CRAWL_USER_AGENT,
            viewport={"width": 1920, "height": 1080},
            locale="en-US",
            timezone_id="America/New_York",
            java_script_enabled=True,
            extra_http_headers={
                key: value
                for key, value in headers_for_request().items()
                if key.lower() not in {"user-agent", "sec-fetch-user"}
            },
        )
        self._context.route("**/*", self._route_request)
        return self._context

    def _route_request(self, route) -> None:
        request = route.request
        if request.resource_type in BLOCKED_RESOURCE_TYPES:
            route.abort()
            return
        lowered = request.url.lower()
        if any(domain in lowered for domain in BLOCKED_RESOURCE_DOMAINS):
            route.abort()
            return
        route.continue_()
