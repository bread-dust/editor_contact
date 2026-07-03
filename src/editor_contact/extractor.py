import re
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

PR_EMAIL_PREFIXES = (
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

NAME_RE = re.compile(
    r"\b([A-Z][a-zA-Z.'-]+(?:\s+[A-Z][a-zA-Z.'-]+){1,3})\b"
)


class Extractor:
    def analyze_pages(self, domain: str, pages: Iterable[Page]) -> ContactResult:
        result = ContactResult(domain=domain)
        people: List[Person] = []
        source_by_url: Dict[str, Source] = {}
        all_editor_emails: List[str] = []
        all_pr_emails: List[str] = []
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
            if matched_terms or extract_emails(page.html):
                source_by_url[page.final_url or page.url] = Source(
                    url=page.final_url or page.url,
                    title=page.title,
                    source_type="official",
                    matched_terms=matched_terms,
                    snippet=self._snippet(page.text, matched_terms),
                )

            emails = extract_emails(page.html + " " + page.text)
            editorial, pr, general = self._classify_emails(emails)
            all_editor_emails.extend(editorial)
            all_pr_emails.extend(pr)
            all_general_emails.extend(general)

            people.extend(self._extract_people(page, matched_terms))

        result.editorial_emails = unique_preserve_order(all_editor_emails)
        result.pr_submission_emails = unique_preserve_order(all_pr_emails)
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
                editorial, pr, general = self._classify_emails(extract_emails(clue.snippet + " " + clue.title))
                result.editorial_emails = unique_preserve_order(result.editorial_emails + editorial)
                result.pr_submission_emails = unique_preserve_order(result.pr_submission_emails + pr)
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
        result.pr_submission_emails = unique_preserve_order(result.pr_submission_emails + other.pr_submission_emails)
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
        pr = []
        general = []
        for email in emails:
            prefix = email.split("@", 1)[0].lower().replace(".", "").replace("-", "").replace("_", "")
            if prefix.startswith(EDITOR_EMAIL_PREFIXES):
                editorial.append(email)
            elif prefix.startswith(PR_EMAIL_PREFIXES):
                pr.append(email)
            elif prefix.startswith(GENERAL_EMAIL_PREFIXES):
                general.append(email)
            else:
                general.append(email)
        return unique_preserve_order(editorial), unique_preserve_order(pr), unique_preserve_order(general)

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
        if official_sources and (result.editorial_emails or result.editor_names):
            return "High"
        if official_sources and (result.pr_submission_emails or result.general_emails or result.people):
            return "Medium"
        if result.sources or result.general_emails:
            return "Low"
        return "Low"

    def _contactability_score(self, result: ContactResult) -> int:
        score = 0
        if result.editorial_emails:
            score += 45
        if result.pr_submission_emails:
            score += 35
        if result.general_emails:
            score += 20
        if result.editor_names:
            score += 15
        if any(source.source_type == "official" for source in result.sources):
            score += 10
        if any(source.source_type == "third_party_profile" for source in result.sources):
            score += 5
        return min(score, 100)
