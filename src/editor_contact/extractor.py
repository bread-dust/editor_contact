import json
import re
from html import unescape
from html.parser import HTMLParser
from typing import Dict, Iterable, List, Tuple
from urllib.parse import urlparse

from .models import ContactResult, Page, Person, Source
from .utils import clean_text, extract_emails, unique_preserve_order


EDITOR_ROLE_TERMS = [
    "editor",
    "editor-in-chief",
    "editor in chief",
    "managing editor",
    "senior editor",
    "associate editor",
    "editorial director",
    "editorial team",
    "content director",
    "head of content",
    "director of content",
    "content manager",
]

PRESS_ROLE_TERMS = [
    "press contact",
    "media contact",
    "media relations",
    "public relations",
    "communications director",
    "director of communications",
    "communications manager",
    "pr contact",
    "partnerships manager",
    "marketing manager",
]

AUTHOR_TERMS = [
    "written by",
    "reviewed by",
    "edited by",
    "medically reviewed by",
    "author bio",
    "editorial policy",
]

EDITOR_EMAIL_PREFIXES = (
    "editor",
    "editors",
    "editorial",
    "managingeditor",
    "submissions",
    "submit",
    "contribute",
    "tips",
)

ROLE_EMAIL_EXCLUDE_PREFIXES = (
    "press",
    "media",
    "pr",
    "communications",
    "communication",
    "marketing",
    "partnerships",
    "partnership",
    "advertise",
    "advertising",
)

GENERAL_EMAIL_PREFIXES = ("info", "hello", "contact", "support", "admin", "office", "team")

PERSON_EMAIL_EXCLUDE_PREFIXES = (
    "abuse",
    "account",
    "accounts",
    "billing",
    "careers",
    "career",
    "customerservice",
    "help",
    "hr",
    "jobs",
    "legal",
    "newsletter",
    "noreply",
    "no-reply",
    "privacy",
    "sales",
    "service",
    "subscribe",
    "webmaster",
)

NAME_RE = re.compile(
    r"\b([A-Z][a-zA-Z.'-]+(?:\s+[A-Z][a-zA-Z.'-]+){1,3})\b"
)

STRUCTURED_BLOCK_MARKERS = (
    "author",
    "byline",
    "editor",
    "masthead",
    "person",
    "profile",
    "staff",
    "team",
)

META_AUTHOR_NAMES = {"author", "article:author", "parsely-author", "twitter:creator"}


class Extractor:
    def analyze_pages(self, domain: str, pages: Iterable[Page]) -> ContactResult:
        result = ContactResult(domain=domain)
        people: List[Person] = []
        source_by_url: Dict[str, Source] = {}
        all_editor_emails: List[str] = []
        all_person_emails: List[str] = []
        all_general_emails: List[str] = []
        notes: List[str] = []

        for page in pages:
            if page.blocked_reason:
                notes.append(f"{page.url}: blocked ({page.blocked_reason})")
                continue
            if page.error:
                notes.append(f"{page.url}: {page.error}")
                continue
            matched_terms = self._matched_terms(page.text + " " + page.html)
            structured_people = self._extract_structured_people(page)
            people.extend(structured_people)
            structured_emails = [person.email for person in structured_people if person.email]
            structured_terms = [person.role for person in structured_people if person.role]

            if matched_terms or structured_terms or structured_people or extract_emails(page.html):
                source_by_url[page.final_url or page.url] = Source(
                    url=page.final_url or page.url,
                    title=page.title,
                    source_type="official",
                    matched_terms=unique_preserve_order(matched_terms + structured_terms),
                    snippet=self._snippet(page.text, matched_terms + structured_terms),
                )

            emails = extract_emails(page.html + " " + page.text) + structured_emails
            editorial, person_emails, general = self._classify_emails(emails)
            all_editor_emails.extend(editorial)
            all_person_emails.extend(person_emails)
            all_general_emails.extend(general)

            people.extend(self._extract_people(page, matched_terms))

        result.editorial_emails = unique_preserve_order(all_editor_emails)
        result.person_emails = unique_preserve_order(all_person_emails)
        result.pr_submission_emails = []
        result.general_emails = unique_preserve_order(all_general_emails)
        result.people = self._dedupe_people(people)
        result.editor_names = unique_preserve_order(
            person.name for person in result.people if self._is_editor_role(person.role)
        )
        result.sources = list(source_by_url.values())
        result.notes = unique_preserve_order(notes)
        result.confidence = self._confidence(result)
        result.evidence_confidence = result.confidence
        result.contactability_score = self._contactability_score(result)
        return result

    def merge_search_clues(self, result: ContactResult, clues: Iterable[Source]) -> ContactResult:
        existing_urls = {source.url for source in result.sources}
        for clue in clues:
            if clue.url not in existing_urls:
                result.sources.append(clue)
                existing_urls.add(clue.url)
            if clue.source_type in {"official_search_result", "search", "pdf"}:
                editorial, person_emails, general = self._classify_emails(extract_emails(clue.snippet + " " + clue.title))
                result.editorial_emails = unique_preserve_order(result.editorial_emails + editorial)
                result.person_emails = unique_preserve_order(result.person_emails + person_emails)
                result.general_emails = unique_preserve_order(result.general_emails + general)
            result.people = self._dedupe_people(result.people + self._people_from_text(clue.snippet, clue.url, clue.source_type))
        result.editor_names = unique_preserve_order(
            person.name for person in result.people if self._is_editor_role(person.role)
        )
        result.confidence = self._confidence(result)
        result.evidence_confidence = result.confidence
        result.contactability_score = self._contactability_score(result)
        return result

    def merge_result(self, result: ContactResult, other: ContactResult) -> ContactResult:
        result.editor_names = unique_preserve_order(result.editor_names + other.editor_names)
        result.editorial_emails = unique_preserve_order(result.editorial_emails + other.editorial_emails)
        result.person_emails = unique_preserve_order(result.person_emails + other.person_emails)
        result.pr_submission_emails = []
        result.general_emails = unique_preserve_order(result.general_emails + other.general_emails)
        result.people = self._dedupe_people(result.people + other.people)
        existing_urls = {source.url for source in result.sources}
        for source in other.sources:
            if source.url not in existing_urls:
                result.sources.append(source)
                existing_urls.add(source.url)
        result.notes = unique_preserve_order(result.notes + other.notes)
        result.confidence = self._confidence(result)
        result.evidence_confidence = result.confidence
        result.contactability_score = self._contactability_score(result)
        return result

    def _classify_emails(self, emails: Iterable[str]) -> Tuple[List[str], List[str], List[str]]:
        editorial = []
        person_emails = []
        general = []
        for email in emails:
            prefix = email.split("@", 1)[0].lower().replace(".", "").replace("-", "").replace("_", "")
            if prefix.startswith(EDITOR_EMAIL_PREFIXES):
                editorial.append(email)
            elif self._is_person_email(email):
                person_emails.append(email)
            elif prefix.startswith(GENERAL_EMAIL_PREFIXES):
                continue
            else:
                continue
        return (
            unique_preserve_order(editorial),
            unique_preserve_order(person_emails),
            unique_preserve_order(general),
        )

    def _is_person_email(self, email: str) -> bool:
        local = email.split("@", 1)[0].lower()
        compact = local.replace(".", "").replace("-", "").replace("_", "")
        if not compact.isalpha() or len(compact) < 3:
            return False
        if compact.startswith(PERSON_EMAIL_EXCLUDE_PREFIXES):
            return False
        if compact.startswith(EDITOR_EMAIL_PREFIXES + ROLE_EMAIL_EXCLUDE_PREFIXES + GENERAL_EMAIL_PREFIXES):
            return False
        parts = [part for part in re.split(r"[._-]+", local) if part]
        if len(parts) >= 2 and all(part.isalpha() for part in parts):
            return True
        return bool(compact.isalpha() and 3 <= len(compact) <= 24)

    def _extract_structured_people(self, page: Page) -> List[Person]:
        people = []
        people.extend(self._people_from_json_ld(page))
        people.extend(self._people_from_meta_author(page))
        people.extend(self._people_from_html_blocks(page))
        return self._dedupe_people(people)

    def _people_from_json_ld(self, page: Page) -> List[Person]:
        people = []
        for raw_script in JsonLdExtractor.extract(page.html):
            for item in self._json_ld_items(raw_script):
                people.extend(self._people_from_json_ld_item(item, page.final_url or page.url))
        return people

    def _json_ld_items(self, raw_script: str) -> List[object]:
        try:
            data = json.loads(unescape(raw_script).strip())
        except (json.JSONDecodeError, TypeError):
            return []
        items = []
        stack = [data]
        while stack:
            item = stack.pop()
            items.append(item)
            if isinstance(item, dict):
                graph = item.get("@graph")
                if isinstance(graph, list):
                    stack.extend(graph)
            elif isinstance(item, list):
                stack.extend(item)
        return items

    def _people_from_json_ld_item(self, item: object, source_url: str) -> List[Person]:
        if not isinstance(item, dict):
            return []
        people = []
        item_type = self._json_ld_type(item.get("@type"))
        if item_type == "person":
            person = self._person_from_structured_dict(item, source_url, default_role="")
            if person:
                people.append(person)
        for key in ("author", "editor", "reviewedBy", "contributor", "employee"):
            role = self._role_for_json_ld_key(key)
            for value in self._as_list(item.get(key)):
                person = self._person_from_structured_value(value, source_url, role)
                if person:
                    people.append(person)
        return people

    def _person_from_structured_value(self, value: object, source_url: str, role: str) -> Person:
        if isinstance(value, dict):
            return self._person_from_structured_dict(value, source_url, role)
        if isinstance(value, str):
            return self._person_from_name(value, role, source_url, "High")
        return None

    def _person_from_structured_dict(self, data: Dict[str, object], source_url: str, default_role: str) -> Person:
        name = str(data.get("name") or "").strip()
        role = str(data.get("jobTitle") or data.get("roleName") or default_role or "").strip()
        email = str(data.get("email") or "").replace("mailto:", "").strip()
        person = self._person_from_name(name, role, source_url, "High")
        if person and email and self._is_person_email(email):
            person.email = email
        return person

    def _people_from_meta_author(self, page: Page) -> List[Person]:
        people = []
        for name in MetaExtractor.extract_authors(page.html):
            person = self._person_from_name(name, "Author", page.final_url or page.url, "High")
            if person:
                people.append(person)
        return people

    def _people_from_html_blocks(self, page: Page) -> List[Person]:
        people = []
        for block in StructuredBlockExtractor.extract(page.html):
            text = clean_text(block)
            if not text:
                continue
            emails = [email for email in extract_emails(text) if self._is_person_email(email)]
            role = self._best_role(text.lower()) or self._role_from_block_text(text)
            for person in self._people_from_text(text, page.final_url or page.url, "official"):
                people.append(person)
            for email in emails:
                matched = False
                for person in people:
                    if not person.email and self._email_matches_name(email, person.name):
                        person.email = email
                        matched = True
                        break
                if not matched:
                    inferred_name = self._name_from_email(email)
                    person = self._person_from_name(inferred_name, role, page.final_url or page.url, "High")
                    if person:
                        person.email = email
                        people.append(person)
        return people

    def _role_from_block_text(self, text: str) -> str:
        lowered = text.lower()
        if "by " in lowered or "author" in lowered:
            return "Author"
        return ""

    def _person_from_name(self, name: str, role: str, source_url: str, confidence: str) -> Person:
        name = self._clean_name_candidate(name)
        if not name or self._bad_name(name):
            return None
        return Person(name=name, role=role, source_url=source_url, confidence=confidence)

    def _clean_name_candidate(self, name: str) -> str:
        parts = clean_text(name).split()
        role_words = {
            "associate",
            "author",
            "content",
            "director",
            "editor",
            "editorial",
            "manager",
            "managing",
            "reviewer",
            "senior",
            "writer",
        }
        while len(parts) > 2 and parts[-1].lower().strip(".,:;") in role_words:
            parts.pop()
        return " ".join(parts)

    def _json_ld_type(self, value: object) -> str:
        if isinstance(value, list) and value:
            value = value[0]
        return str(value or "").lower()

    def _role_for_json_ld_key(self, key: str) -> str:
        return {
            "author": "Author",
            "editor": "Editor",
            "reviewedBy": "Reviewer",
            "contributor": "Contributor",
            "employee": "",
        }.get(key, "")

    def _as_list(self, value: object) -> List[object]:
        if isinstance(value, list):
            return value
        if value is None:
            return []
        return [value]

    def _email_matches_name(self, email: str, name: str) -> bool:
        local = email.split("@", 1)[0].lower()
        parts = [part.lower() for part in re.split(r"[._-]+", local) if part]
        name_parts = [part.lower().strip(".'-") for part in name.split() if part]
        return bool(parts and name_parts and all(part in name_parts for part in parts[:2]))

    def _name_from_email(self, email: str) -> str:
        local = email.split("@", 1)[0]
        parts = [part for part in re.split(r"[._-]+", local) if part]
        if not parts:
            return local.title()
        return " ".join(part.capitalize() for part in parts[:3])

    def _extract_people(self, page: Page, matched_terms: List[str]) -> List[Person]:
        people = []
        if not matched_terms:
            return people
        text = page.text
        for term in matched_terms:
            for window in self._windows_around(text, term):
                people.extend(self._people_from_text(window, page.final_url or page.url, "official"))
        return people

    def _people_from_text(self, text: str, source_url: str, source_type: str) -> List[Person]:
        people = []
        lowered = text.lower()
        role = self._best_role(lowered)
        if not role:
            return people
        for name in NAME_RE.findall(text):
            name = self._clean_name_candidate(name)
            if self._bad_name(name):
                continue
            people.append(
                Person(
                    name=name,
                    role=role,
                    source_url=source_url,
                    confidence=self._person_confidence(source_type),
                )
            )
        return people

    def _person_confidence(self, source_type: str) -> str:
        if source_type == "official":
            return "High"
        if source_type == "official_search_result":
            return "Medium"
        return "Low"

    def _best_role(self, lowered_text: str) -> str:
        for term in EDITOR_ROLE_TERMS + PRESS_ROLE_TERMS + AUTHOR_TERMS:
            if term in lowered_text:
                return term.title()
        return ""

    def _matched_terms(self, raw: str) -> List[str]:
        lowered = raw.lower()
        return [
            term
            for term in unique_preserve_order(EDITOR_ROLE_TERMS + PRESS_ROLE_TERMS + AUTHOR_TERMS)
            if term in lowered
        ]

    def _windows_around(self, text: str, term: str, size: int = 260) -> List[str]:
        windows = []
        lowered = text.lower()
        start = 0
        while True:
            index = lowered.find(term.lower(), start)
            if index == -1:
                break
            windows.append(text[max(0, index - size): index + size])
            start = index + len(term)
        return windows[:8]

    def _snippet(self, text: str, terms: List[str]) -> str:
        if not terms:
            return clean_text(text[:300])
        windows = self._windows_around(text, terms[0], 180)
        return clean_text(windows[0] if windows else text[:300])

    def _dedupe_people(self, people: Iterable[Person]) -> List[Person]:
        by_key: Dict[Tuple[str, str], Person] = {}
        for person in people:
            key = (person.name.lower(), person.role.lower())
            if key not in by_key:
                by_key[key] = person
            elif not by_key[key].email and person.email:
                by_key[key].email = person.email
        return list(by_key.values())

    def _is_editor_role(self, role: str) -> bool:
        lowered = role.lower()
        return any(term in lowered for term in ["editor", "content", "reviewed", "written"])

    def _bad_name(self, name: str) -> bool:
        lowered = name.lower()
        bad_fragments = [
            "privacy policy",
            "terms conditions",
            "contact us",
            "about us",
            "read more",
            "learn more",
            "all rights",
            "sign up",
            "log in",
            "editorial team",
            "media contact",
            "press contact",
        ]
        if any(fragment in lowered for fragment in bad_fragments):
            return True
        parts = name.split()
        return len(parts) < 2 or len(parts) > 4

    def _confidence(self, result: ContactResult) -> str:
        official_sources = [source for source in result.sources if source.source_type == "official"]
        if official_sources and (result.editorial_emails or result.person_emails or result.editor_names):
            return "High"
        if official_sources and result.people:
            return "Medium"
        if result.sources:
            return "Low"
        return "Low"

    def _contactability_score(self, result: ContactResult) -> int:
        score = 0
        if result.editorial_emails:
            score += 45
        if result.person_emails:
            score += 40
        if result.editor_names:
            score += 15
        if any(source.source_type == "official" for source in result.sources):
            score += 10
        if any(source.source_type == "third_party_profile" for source in result.sources):
            score += 5
        return min(score, 100)


class JsonLdExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.scripts: List[str] = []
        self._in_json_ld = False
        self._parts: List[str] = []

    @classmethod
    def extract(cls, html: str) -> List[str]:
        parser = cls()
        parser.feed(html or "")
        return parser.scripts

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag != "script":
            return
        attrs_dict = {key.lower(): value for key, value in attrs}
        script_type = (attrs_dict.get("type") or "").lower()
        if "ld+json" in script_type:
            self._in_json_ld = True
            self._parts = []

    def handle_endtag(self, tag: str) -> None:
        if tag == "script" and self._in_json_ld:
            self.scripts.append("".join(self._parts))
            self._in_json_ld = False
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._in_json_ld:
            self._parts.append(data)


class MetaExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.authors: List[str] = []

    @classmethod
    def extract_authors(cls, html: str) -> List[str]:
        parser = cls()
        parser.feed(html or "")
        return unique_preserve_order(parser.authors)

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag != "meta":
            return
        attrs_dict = {key.lower(): value for key, value in attrs}
        key = (attrs_dict.get("name") or attrs_dict.get("property") or "").lower()
        content = attrs_dict.get("content") or ""
        if key in META_AUTHOR_NAMES and content:
            self.authors.extend(self._split_author_content(content))

    def _split_author_content(self, content: str) -> List[str]:
        return [
            clean_text(part)
            for part in re.split(r"\s*(?:,|;|\band\b|&)\s*", content)
            if clean_text(part)
        ]


class StructuredBlockExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: List[str] = []
        self._capture_depth = 0
        self._parts: List[str] = []

    @classmethod
    def extract(cls, html: str) -> List[str]:
        parser = cls()
        parser.feed(html or "")
        return parser.blocks

    def handle_starttag(self, tag: str, attrs) -> None:
        attrs_dict = {key.lower(): value for key, value in attrs}
        if self._capture_depth:
            self._capture_depth += 1
        elif self._is_structured_block(tag, attrs_dict):
            self._capture_depth = 1
            self._parts = []
        if self._capture_depth and tag in {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self._parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if not self._capture_depth:
            return
        if tag in {"p", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self._parts.append(" ")
        self._capture_depth -= 1
        if self._capture_depth == 0:
            text = clean_text(" ".join(self._parts))
            if text:
                self.blocks.append(text)
            self._parts = []

    def handle_data(self, data: str) -> None:
        if self._capture_depth:
            self._parts.append(data)

    def _is_structured_block(self, tag: str, attrs: Dict[str, str]) -> bool:
        if tag in {"article", "section", "address"}:
            attr_text = " ".join(str(value or "").lower() for value in attrs.values())
        else:
            attr_text = " ".join(str(attrs.get(key) or "").lower() for key in ("class", "id", "itemprop", "itemtype", "rel"))
        if "schema.org/person" in attr_text:
            return True
        return any(marker in attr_text for marker in STRUCTURED_BLOCK_MARKERS)
