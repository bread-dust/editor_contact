import re
from html import unescape
from html.parser import HTMLParser
from typing import Iterable, List
from urllib.parse import urlparse


EMAIL_RE = re.compile(
    r"(?<![\w.+-])([A-Z0-9._%+\-]+@[A-Z0-9.\-]+\.[A-Z]{2,})(?![\w.+-])",
    re.IGNORECASE,
)


def normalize_domain(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Domain cannot be empty.")
    if "://" not in value:
        value = "https://" + value
    parsed = urlparse(value)
    host = parsed.netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    if not host:
        raise ValueError(f"Could not parse domain from {value!r}.")
    return host


def root_urls(domain: str) -> List[str]:
    return [f"https://{domain}", f"https://www.{domain}", f"http://{domain}"]


def same_domain(url: str, domain: str) -> bool:
    host = urlparse(url).netloc.lower()
    if host.startswith("www."):
        host = host[4:]
    return host == domain


def clean_text(text: str) -> str:
    text = unescape(text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def unique_preserve_order(items: Iterable[str]) -> List[str]:
    seen = set()
    output = []
    for item in items:
        key = item.strip()
        lowered = key.lower()
        if key and lowered not in seen:
            seen.add(lowered)
            output.append(key)
    return output


def extract_emails(raw: str) -> List[str]:
    emails = []
    for email in EMAIL_RE.findall(raw):
        email = _clean_email(email.strip(".,;:()[]{}<>\"'"))
        if _looks_like_asset(email):
            continue
        emails.append(email)
    return unique_preserve_order(emails)


def _clean_email(email: str) -> str:
    common_tlds = [
        "com",
        "org",
        "net",
        "edu",
        "gov",
        "io",
        "app",
        "de",
        "fr",
        "nl",
        "ru",
        "ca",
        "eu",
        "vn",
        "jp",
        "ie",
        "direct",
    ]
    lowered = email.lower()
    for tld in common_tlds:
        marker = "." + tld
        index = lowered.find(marker)
        if index == -1:
            continue
        end = index + len(marker)
        if end < len(email) and email[end].isalpha():
            email = email[:end]
            break
    if "@" not in email:
        return email
    local, domain = email.split("@", 1)
    lowered_local = local.lower()
    if lowered_local in {"uscontact", "ukcontact"}:
        return "contact@" + domain
    if any(ch.isdigit() for ch in local) and lowered_local.endswith("contact"):
        return "contact@" + domain
    return email


def _looks_like_asset(email: str) -> bool:
    lowered = email.lower()
    bad_suffixes = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js")
    if lowered.endswith(bad_suffixes):
        return True
    if any(marker in lowered for marker in ("@2x", "@3x", "@1x")):
        return True
    if "@" in lowered:
        domain = lowered.split("@", 1)[1]
        if domain.startswith(("2x", "3x", "1x")):
            return True
    return False


class SimpleHTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: List[str] = []
        self.title_parts: List[str] = []
        self._in_title = False
        self.links: List[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        attrs_dict = dict(attrs)
        if tag == "title":
            self._in_title = True
        if tag == "a":
            href = attrs_dict.get("href")
            if href:
                self.links.append(href)
        if tag in {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
        if tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self.parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self.title_parts.append(data)
        self.parts.append(data)

    @property
    def text(self) -> str:
        return clean_text(" ".join(self.parts))

    @property
    def title(self) -> str:
        return clean_text(" ".join(self.title_parts))
