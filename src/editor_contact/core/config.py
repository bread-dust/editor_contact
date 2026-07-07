import os
from dataclasses import dataclass
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parents[3]
DATA_DIR = BASE_DIR / "data"
LOG_DIR = BASE_DIR / "logs"


@dataclass
class AppConfig:
    max_pages: int = 35
    timeout: int = 12
    max_retries: int = 3
    max_search_results: int = 20
    respect_robots: bool = True
    browser_fallback: bool = True
    ai_nav: bool = False
    ai_review: bool = False
    ai_base_url: str = ""
    ai_api_key: str = ""
    ai_model: str = "gpt-4.1-mini"
    ai_timeout: int = 30
    sitemap_fetch_limit: int = 8
    sitemap_url_limit: int = 120
    log_level: str = "WARNING"

    @classmethod
    def from_env(cls) -> "AppConfig":
        return cls(
            max_pages=int(os.environ.get("EDITOR_CONTACT_MAX_PAGES", "35")),
            timeout=int(os.environ.get("EDITOR_CONTACT_TIMEOUT", "12")),
            max_retries=int(os.environ.get("EDITOR_CONTACT_MAX_RETRIES", "3")),
            max_search_results=int(os.environ.get("EDITOR_CONTACT_MAX_SEARCH_RESULTS", "20")),
            respect_robots=os.environ.get("EDITOR_CONTACT_IGNORE_ROBOTS", "").lower() not in {"1", "true", "yes"},
            browser_fallback=os.environ.get("EDITOR_CONTACT_NO_BROWSER", "").lower() not in {"1", "true", "yes"},
            ai_nav=os.environ.get("EDITOR_CONTACT_AI_NAV", "").lower() in {"1", "true", "yes"},
            ai_review=os.environ.get("EDITOR_CONTACT_AI_REVIEW", "").lower() in {"1", "true", "yes"},
            ai_base_url=(
                os.environ.get("EDITOR_CONTACT_AI_BASE_URL")
                or os.environ.get("OPENAI_BASE_URL")
                or "http://8.135.23.5:8080"
            ),
            ai_api_key=(
                os.environ.get("EDITOR_CONTACT_AI_KEY")
                or os.environ.get("OPENAI_API_KEY")
                or os.environ.get("SUB2API_KEY")
                or ""
            ),
            ai_model=os.environ.get("EDITOR_CONTACT_AI_MODEL", "gpt-4.1-mini"),
            ai_timeout=int(os.environ.get("EDITOR_CONTACT_AI_TIMEOUT", "30")),
            sitemap_fetch_limit=int(os.environ.get("EDITOR_CONTACT_SITEMAP_FETCH_LIMIT", "8")),
            sitemap_url_limit=int(os.environ.get("EDITOR_CONTACT_SITEMAP_URL_LIMIT", "120")),
            log_level=os.environ.get("EDITOR_CONTACT_LOG_LEVEL", "WARNING"),
        )


CRAWL_CONTACT_PATHS_PRIMARY = [
    "/contact",
    "/contact-us",
    "/about",
    "/about-us",
    "/team",
    "/our-team",
    "/media",
    "/press",
    "/press-room",
    "/newsroom",
    "/advertise",
    "/advertising",
    "/write-for-us",
    "/contribute",
    "/contributors",
    "/submit",
    "/editorial-policy",
    "/authors",
]

CRAWL_CONTACT_PATHS_FALLBACK = [
    "/blog",
    "/privacy",
    "/privacy-policy",
    "/terms",
    "/terms-of-service",
]

SITEMAP_FALLBACK_PATHS = [
    "/sitemap.xml",
    "/sitemap_index.xml",
    "/post-sitemap.xml",
    "/page-sitemap.xml",
    "/sitemap.txt",
    "/sitemap-index.xml",
]

PAGE_PRIORITY_KEYWORDS = {
    "P1": ["contact", "contact-us", "about", "about-us", "impressum", "kontakt"],
    "P2": ["write-for-us", "contribute", "guest-post", "submit", "editorial", "team", "authors", "masthead"],
    "P3": ["press", "media", "newsroom", "advertise", "advertising", "partner", "partnerships", "sponsor"],
    "P4": ["resources", "blog", "articles", "magazine", "news"],
    "P5": ["privacy", "terms"],
}
