from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class Source:
    url: str
    title: str = ""
    source_type: str = "official"
    matched_terms: List[str] = field(default_factory=list)
    snippet: str = ""


@dataclass
class Person:
    name: str
    role: str = ""
    email: str = ""
    source_url: str = ""
    confidence: str = "Low"


@dataclass
class PipelineEvent:
    stage: str
    status: str
    duration_ms: int = 0
    message: str = ""


@dataclass
class ContactResult:
    domain: str
    editor_names: List[str] = field(default_factory=list)
    editorial_emails: List[str] = field(default_factory=list)
    person_emails: List[str] = field(default_factory=list)
    pr_submission_emails: List[str] = field(default_factory=list)
    general_emails: List[str] = field(default_factory=list)
    people: List[Person] = field(default_factory=list)
    sources: List[Source] = field(default_factory=list)
    confidence: str = "Low"
    evidence_confidence: str = "Low"
    contactability_score: int = 0
    ai_review: Dict[str, object] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)
    pipeline_events: List[PipelineEvent] = field(default_factory=list)

    def to_dict(self) -> Dict[str, object]:
        return {
            "domain": self.domain,
            "editor_names": self.editor_names,
            "editorial_emails": self.editorial_emails,
            "person_emails": self.person_emails,
            "pr_submission_emails": self.pr_submission_emails,
            "general_emails": self.general_emails,
            "people": [person.__dict__ for person in self.people],
            "sources": [source.__dict__ for source in self.sources],
            "confidence": self.confidence,
            "evidence_confidence": self.evidence_confidence,
            "contactability_score": self.contactability_score,
            "ai_review": self.ai_review,
            "notes": self.notes,
            "pipeline_events": [event.__dict__ for event in self.pipeline_events],
        }


@dataclass
class Page:
    url: str
    status: int
    final_url: str
    html: str
    text: str
    title: str = ""
    headers: Dict[str, str] = field(default_factory=dict)
    error: Optional[str] = None
    blocked_reason: Optional[str] = None
    rate_limited: bool = False
    fetch_method: str = "urllib"
