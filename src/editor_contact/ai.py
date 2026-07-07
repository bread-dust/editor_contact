import json
import logging
import re
from html.parser import HTMLParser
from typing import Dict, Iterable, List, Optional
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

from .models import ContactResult
from .utils import clean_text, same_domain, unique_preserve_order

logger = logging.getLogger(__name__)


NAV_SYSTEM_PROMPT = """\
You classify website links for public editorial, PR, submission, and outreach contact discovery.
The website may be in any language. Classify by meaning, not by language.

Return ONLY a JSON object with a "links" array. Include only useful links with this shape:
{
  "links": [
    {"url": "https://example.com/contact", "tier": "P1", "reason": "contact page"}
  ]
}

Tiers:
P1 = contact, about, impressum, team, masthead
P2 = write for us, contribute, guest post, submit, editorial guidelines, authors
P3 = press, media kit, newsroom, advertise, sponsor, partnerships
P4 = blog, articles, magazine, news, resources

Omit login, cart, account, search, language switchers, social media, privacy, and terms.
Return at most 12 links.
"""


REVIEW_SYSTEM_PROMPT = """\
You review a public contact-discovery result for outreach research.
Use only the provided JSON. Do not invent contacts.

Return ONLY valid JSON with this exact shape:
{
  "best_contact_type": "editorial|person|manual_review|none",
  "best_contacts": ["..."],
  "recommended_next_action": "...",
  "manual_review_needed": false,
  "risk_notes": ["..."]
}
"""


class AIUnavailable(RuntimeError):
    pass


class AIClient:
    def __init__(self, api_key: str, base_url: str, model: str, timeout: int = 30) -> None:
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout

    @property
    def available(self) -> bool:
        return bool(self.api_key and self.base_url and self.model)

    def json_chat(self, system: str, user: str, max_tokens: int = 1200) -> object:
        if not self.available:
            raise AIUnavailable("AI API key/base URL/model is not configured")
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": 0.1,
            "max_tokens": max_tokens,
        }
        data = json.dumps(payload).encode("utf-8")
        request = Request(
            f"{self.base_url}/v1/chat/completions",
            data=data,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urlopen(request, timeout=self.timeout) as response:
            body = json.loads(response.read().decode("utf-8", errors="replace"))
        content = body["choices"][0]["message"]["content"]
        return parse_ai_json(content)


def parse_ai_json(content: str) -> object:
    try:
        return json.loads(content)
    except (json.JSONDecodeError, TypeError):
        pass
    match = re.search(r"```(?:json)?\s*\n?(.*?)\n?\s*```", content, re.DOTALL)
    if match:
        return json.loads(match.group(1))
    raise ValueError("Failed to parse JSON from AI response")


def classify_nav_links(
    domain: str,
    html: str,
    base_url: str,
    client: AIClient,
    limit: int = 80,
) -> List[str]:
    links = extract_anchor_links(html, base_url, domain)[:limit]
    if not links:
        return []
    user = json.dumps({"domain": domain, "links": links}, ensure_ascii=False, indent=2)
    try:
        raw = client.json_chat(NAV_SYSTEM_PROMPT, user, max_tokens=1800)
    except Exception as exc:
        logger.warning("AI nav classification failed for %s: %s", domain, exc)
        return []
    if isinstance(raw, dict):
        raw = raw.get("links", [])
    if not isinstance(raw, list):
        return []
    urls = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        tier = str(item.get("tier") or "").strip().upper()
        if tier not in {"P1", "P2", "P3", "P4"}:
            continue
        absolute = urljoin(base_url, url)
        if url and same_domain(absolute, domain):
            urls.append(absolute.split("#", 1)[0])
    return unique_preserve_order(urls)[:12]


def review_contact_result(result: ContactResult, client: AIClient) -> Optional[Dict[str, object]]:
    payload = {
        "domain": result.domain,
        "editor_names": result.editor_names,
        "editorial_emails": result.editorial_emails,
        "person_emails": result.person_emails,
        "general_emails": result.general_emails,
        "people": [person.__dict__ for person in result.people[:20]],
        "sources": [source.__dict__ for source in result.sources[:20]],
        "confidence": result.confidence,
        "evidence_confidence": result.evidence_confidence,
        "contactability_score": result.contactability_score,
        "notes": result.notes[:12],
    }
    try:
        raw = client.json_chat(REVIEW_SYSTEM_PROMPT, json.dumps(payload, ensure_ascii=False, indent=2), max_tokens=1000)
    except Exception as exc:
        logger.warning("AI review failed for %s: %s", result.domain, exc)
        return None
    if not isinstance(raw, dict):
        return None
    return normalize_review(raw)


def normalize_review(raw: Dict[str, object]) -> Dict[str, object]:
    contact_type = str(raw.get("best_contact_type") or "manual_review").strip().lower()
    valid_types = {"editorial", "person", "manual_review", "none"}
    if contact_type not in valid_types:
        contact_type = "manual_review"
    contacts = [str(item).strip() for item in _as_list(raw.get("best_contacts")) if str(item).strip()]
    notes = [str(item).strip() for item in _as_list(raw.get("risk_notes")) if str(item).strip()]
    return {
        "best_contact_type": contact_type,
        "best_contacts": contacts[:6],
        "recommended_next_action": str(raw.get("recommended_next_action") or "").strip(),
        "manual_review_needed": bool(raw.get("manual_review_needed")),
        "risk_notes": notes[:6],
    }


def extract_anchor_links(html: str, base_url: str, domain: str) -> List[Dict[str, str]]:
    parser = AnchorExtractor()
    parser.feed(html or "")
    links = []
    seen = set()
    for raw in parser.links:
        href = raw["href"].strip()
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        url = urljoin(base_url, href)
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"} or not same_domain(url, domain):
            continue
        normalized = url.split("#", 1)[0]
        if normalized in seen:
            continue
        seen.add(normalized)
        text = clean_text(raw["text"])[:120]
        links.append({"url": normalized, "text": text})
    return links


class AnchorExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: List[Dict[str, str]] = []
        self._current_href: Optional[str] = None
        self._current_text: List[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag != "a":
            return
        href = dict(attrs).get("href")
        if href:
            self._current_href = href
            self._current_text = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self._current_href:
            self.links.append({"href": self._current_href, "text": " ".join(self._current_text)})
            self._current_href = None
            self._current_text = []

    def handle_data(self, data: str) -> None:
        if self._current_href:
            self._current_text.append(data)


def _as_list(value: object) -> Iterable[object]:
    if isinstance(value, list):
        return value
    return []
