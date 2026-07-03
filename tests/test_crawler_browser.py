import unittest

from editor_contact.crawler import CrawlConfig, Crawler
from editor_contact.models import Page


class CrawlerBrowserFallbackTest(unittest.TestCase):
    def test_browser_fallback_triggers_for_blocked_page(self):
        crawler = Crawler(CrawlConfig(browser_fallback=True))
        page = Page(
            url="https://example.com/contact",
            status=403,
            final_url="https://example.com/contact",
            html="Access denied",
            text="Access denied",
            blocked_reason="HTTP 403",
        )

        self.assertTrue(crawler._should_browser_fallback(page))

    def test_browser_fallback_does_not_trigger_for_rate_limit(self):
        crawler = Crawler(CrawlConfig(browser_fallback=True))
        page = Page(
            url="https://example.com/contact",
            status=429,
            final_url="https://example.com/contact",
            html="",
            text="",
            blocked_reason="rate_limited",
            rate_limited=True,
        )

        self.assertFalse(crawler._should_browser_fallback(page))


if __name__ == "__main__":
    unittest.main()
