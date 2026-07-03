from .core.config import AppConfig
from .models import ContactResult
from .pipeline import ContactResearchPipeline


def find_contacts(
    domain_or_url: str,
    max_pages: int = 35,
    timeout: int = 12,
    max_search_results: int = 20,
    browser_fallback: bool = True,
) -> ContactResult:
    config = AppConfig.from_env()
    config.max_pages = max_pages
    config.timeout = timeout
    config.max_search_results = max_search_results
    config.browser_fallback = browser_fallback
    return ContactResearchPipeline(config).run(domain_or_url)
