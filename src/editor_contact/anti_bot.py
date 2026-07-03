import re
import threading
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Dict, Optional, Tuple
from urllib.parse import urlparse


CRAWL_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)

DEFAULT_HEADERS: Dict[str, str] = {
    "User-Agent": CRAWL_USER_AGENT,
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/avif,image/webp,image/apng,*/*;q=0.8"
    ),
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "gzip, deflate",
    "Cache-Control": "no-cache",
    "Pragma": "no-cache",
    "Sec-Ch-Ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Upgrade-Insecure-Requests": "1",
    "DNT": "1",
}

BLOCK_STATUS_CODES = {401, 402, 403, 406, 409, 429, 503}
RETRYABLE_STATUS_CODES = {500, 502, 503, 504}
RATE_LIMIT_COOLDOWN = 600
RATE_LIMIT_COOLDOWN_MAX = 3600
COOLDOWN_MIN = 30

BLOCK_KEYWORDS_HIGH = [
    "verify you are human",
    "are you a robot",
    "are not a robot",
    "checking your browser",
    "just a moment",
    "enable javascript and cookies to continue",
    "attention required",
    "additional verification required",
    "press & hold",
    "press and hold",
    "unusual traffic from your computer",
    "automated requests from your computer",
    "perimeterx",
    "px-captcha",
    "distil_r_captcha",
    "cf-browser-verification",
    "cf-challenge",
    "akamai bot manager",
    "access to this page has been denied",
]

BLOCK_KEYWORDS_LOW = [
    "access denied",
    "access issue",
    "captcha",
    "please verify",
    "blocked",
    "forbidden",
    "security check",
    "cloudflare",
    "incapsula",
    "sucuri",
    "akamai",
    "ip address",
    "contact support",
    "unusual traffic",
    "automated request",
]

BLOCK_TITLE_PATTERNS = [
    "access denied",
    "just a moment",
    "attention required",
    "security check",
    "blocked",
    "403 forbidden",
    "please wait",
    "checking your browser",
    "robot or human",
    "are you a robot",
]


_domain_cooldowns: Dict[str, float] = {}
_cooldown_lock = threading.Lock()


def headers_for_request(referer: Optional[str] = None) -> Dict[str, str]:
    headers = dict(DEFAULT_HEADERS)
    if referer:
        headers["Referer"] = referer
        headers["Sec-Fetch-Site"] = "same-origin"
        headers.pop("Sec-Fetch-User", None)
    return headers


def host_of(url_or_host: str) -> str:
    if "://" in url_or_host or url_or_host.startswith("//"):
        return urlparse(url_or_host).netloc.lower()
    return url_or_host.split("/", 1)[0].lower()


def cooldown_remaining(url_or_host: str) -> float:
    host = host_of(url_or_host)
    if not host:
        return 0.0
    with _cooldown_lock:
        until = _domain_cooldowns.get(host)
        if until is None:
            return 0.0
        remaining = until - time.time()
        if remaining <= 0:
            _domain_cooldowns.pop(host, None)
            return 0.0
        return remaining


def set_cooldown(url_or_host: str, seconds: float) -> float:
    host = host_of(url_or_host)
    if not host:
        return 0.0
    duration = max(COOLDOWN_MIN, min(seconds, RATE_LIMIT_COOLDOWN_MAX))
    with _cooldown_lock:
        _domain_cooldowns[host] = time.time() + duration
    return duration


def clear_domain_cooldown(*hosts: str) -> None:
    keys = set()
    for host in hosts:
        host = host.lower().strip()
        if not host:
            continue
        keys.add(host)
        keys.add(host[4:] if host.startswith("www.") else "www." + host)
    with _cooldown_lock:
        for key in keys:
            _domain_cooldowns.pop(key, None)


def parse_retry_after(value: Optional[str]) -> Optional[float]:
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except (TypeError, ValueError):
        pass
    try:
        dt = parsedate_to_datetime(value)
        if dt is None:
            return None
        now = datetime.now(tz=dt.tzinfo or timezone.utc)
        return max(0.0, (dt - now).total_seconds())
    except Exception:
        return None


class _BodySignalParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts = []
        self.body_parts = []
        self.link_count = 0
        self.script_count = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs) -> None:
        if tag == "title":
            self._in_title = True
        elif tag == "a":
            self.link_count += 1
        elif tag == "script":
            self.script_count += 1

    def handle_endtag(self, tag) -> None:
        if tag == "title":
            self._in_title = False

    def handle_data(self, data) -> None:
        if self._in_title:
            self.title_parts.append(data)
        self.body_parts.append(data)

    @property
    def title(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self.title_parts)).strip().lower()

    @property
    def body_text(self) -> str:
        return re.sub(r"\s+", " ", " ".join(self.body_parts)).strip()


def is_block_page(html: str, status_code: Optional[int]) -> Tuple[bool, Optional[str]]:
    if status_code and status_code in BLOCK_STATUS_CODES:
        return True, f"HTTP {status_code}"
    if not html:
        return False, None

    lowered = html.lower()
    for keyword in BLOCK_KEYWORDS_HIGH:
        if keyword in lowered:
            return True, f"block_keyword:{keyword}"

    parser = _BodySignalParser()
    try:
        parser.feed(html)
    except Exception:
        pass

    for pattern in BLOCK_TITLE_PATTERNS:
        if pattern in parser.title:
            return True, f"block_title:{pattern}"

    body_len = len(parser.body_text)
    for keyword in BLOCK_KEYWORDS_LOW:
        if keyword in lowered:
            if body_len < 200:
                return True, f"keyword:{keyword}+short_body"
            if parser.link_count < 3 and body_len < 500:
                return True, f"keyword:{keyword}+no_nav"

    if body_len < 50 and parser.script_count > 2:
        return True, "js_shell"
    return False, None
