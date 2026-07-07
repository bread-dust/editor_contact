import argparse
import csv
import json
import platform
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Iterable, List, Optional, TextIO

from .core.config import AppConfig
from .core.logging_config import setup_logging
from .models import ContactResult
from .pipeline import ContactResearchPipeline


CSV_FIELDS = [
    "domain",
    "editor_names",
    "people_names",
    "people_roles",
    "editorial_emails",
    "person_emails",
    "pr_submission_emails",
    "general_emails",
    "confidence",
    "evidence_confidence",
    "contactability_score",
    "official_sources",
    "linkedin_sources",
    "third_party_sources",
    "pdf_sources",
    "sources",
    "source_types",
    "ai_review",
    "notes",
    "pipeline",
    "error",
]


def main(argv: List[str] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="editor-contact",
        description="Find public editorial, press, and outreach contacts for domains.",
    )
    parser.add_argument("domains", nargs="*", help="Domain or URL to scan.")
    parser.add_argument("--input", help="Text file with one domain per line.")
    parser.add_argument("--workers", type=int, default=1, help="Concurrent domains for batch CSV runs.")
    parser.add_argument("--max-pages", type=int, default=35, help="Maximum official pages to fetch per domain.")
    parser.add_argument("--timeout", type=int, default=12, help="HTTP timeout in seconds.")
    parser.add_argument("--max-search-results", type=int, default=20, help="Maximum search clues per domain.")
    parser.add_argument("--ignore-robots", action="store_true", help="Do not apply robots.txt rules.")
    parser.add_argument("--no-browser", action="store_true", help="Disable optional Playwright browser fallback.")
    parser.add_argument("--ai-nav", action="store_true", help="Use optional AI to classify same-domain navigation links.")
    parser.add_argument("--ai-review", action="store_true", help="Use optional AI to review the final contact result.")
    parser.add_argument("--ai-base-url", help="OpenAI-compatible AI base URL. Defaults to env/default Sub2API gateway.")
    parser.add_argument("--ai-key", help="OpenAI-compatible AI API key. Prefer env vars for routine use.")
    parser.add_argument("--ai-model", help="AI model for --ai-nav/--ai-review.")
    parser.add_argument("--ai-timeout", type=int, help="AI request timeout in seconds.")
    parser.add_argument("--log-level", default="WARNING", help="Console log level: DEBUG, INFO, WARNING, ERROR.")
    parser.add_argument("--format", choices=["table", "json", "csv"], default="table", help="Output format.")
    parser.add_argument("--output", help="Write output to a file instead of stdout.")
    parser.add_argument("--no-progress", action="store_true", help="Disable terminal progress animation.")
    args = parser.parse_args(argv)

    domains = load_domains(args.domains, args.input)
    if not domains:
        parser.error("provide at least one domain or --input file")

    setup_logging(args.log_level)
    config = build_config(args)
    progress = ProgressReporter(
        total=len(domains),
        enabled=should_enable_progress(args.no_progress),
        stream=sys.stderr,
    )

    if args.format == "csv" and args.output and args.workers > 1:
        run_csv_batch(domains, config, args.output, args.workers, progress)
        return 0

    results = []
    progress.start()
    try:
        for domain in domains:
            progress.set_current(domain)
            results.append(run_domain(domain, config))
            progress.advance(domain)
    finally:
        progress.stop()

    output = render(results, args.format)
    if args.output:
        Path(args.output).write_text(output, encoding="utf-8", newline="")
    else:
        print(output)
    return 0


def load_domains(positional: List[str], input_path: Optional[str]) -> List[str]:
    domains = list(positional or [])
    if input_path:
        domains.extend(
            line.strip()
            for line in Path(input_path).read_text("utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")
        )
    return domains


def build_config(args) -> AppConfig:
    config = AppConfig.from_env()
    config.max_pages = args.max_pages
    config.timeout = args.timeout
    config.max_search_results = args.max_search_results
    config.respect_robots = not args.ignore_robots
    config.browser_fallback = not args.no_browser
    config.ai_nav = args.ai_nav
    config.ai_review = args.ai_review
    if args.ai_base_url:
        config.ai_base_url = args.ai_base_url
    if args.ai_key:
        config.ai_api_key = args.ai_key
    if args.ai_model:
        config.ai_model = args.ai_model
    if args.ai_timeout:
        config.ai_timeout = args.ai_timeout
    config.log_level = args.log_level
    return config


def run_domain(domain: str, config: AppConfig) -> ContactResult:
    return ContactResearchPipeline(config).run(domain)


class ProgressReporter:
    def __init__(self, total: int, enabled: bool, stream: TextIO) -> None:
        self.total = max(total, 0)
        self.enabled = enabled and self.total > 0
        self.stream = stream
        self.completed = 0
        self.current = ""
        self._frames = "|/-\\"
        self._frame_index = 0
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._last_width = 0

    def start(self) -> None:
        if not self.enabled or self._thread:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._spin, daemon=True)
        self._thread.start()

    def set_current(self, domain: str) -> None:
        if not self.enabled:
            return
        with self._lock:
            self.current = domain

    def advance(self, domain: str = "") -> None:
        if not self.enabled:
            return
        with self._lock:
            self.completed += 1
            self.current = domain

    def stop(self) -> None:
        if not self.enabled:
            return
        self._stop_event.set()
        if self._thread:
            self._thread.join(timeout=1)
        with self._lock:
            self.completed = min(self.completed, self.total)
            line = self._line(done=True)
        self._write(line)
        self.stream.write("\n")
        self.stream.flush()

    def _spin(self) -> None:
        while not self._stop_event.wait(0.12):
            with self._lock:
                line = self._line()
                self._frame_index = (self._frame_index + 1) % len(self._frames)
            self._write(line)

    def _line(self, done: bool = False) -> str:
        frame = "OK" if done else self._frames[self._frame_index]
        percent = int((self.completed / self.total) * 100) if self.total else 100
        label = "complete" if done else (self.current or "starting")
        return f"{frame} progress {self.completed}/{self.total} {percent}% {label}"

    def _write(self, line: str) -> None:
        padding = " " * max(0, self._last_width - len(line))
        self.stream.write(f"\r{line}{padding}")
        self.stream.flush()
        self._last_width = len(line)


def should_enable_progress(disabled: bool, stream: TextIO = sys.stderr) -> bool:
    if disabled:
        return False
    return platform.system() == "Darwin" and stream.isatty()


def run_csv_batch(
    domains: List[str],
    config: AppConfig,
    output_path: str,
    workers: int,
    progress: Optional[ProgressReporter] = None,
) -> None:
    out_path = Path(output_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    progress = progress or ProgressReporter(total=len(domains), enabled=False, stream=sys.stderr)
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        progress.start()
        try:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(run_domain, domain, config): domain for domain in domains}
                for future in as_completed(futures):
                    domain = futures[future]
                    progress.set_current(domain)
                    try:
                        row = result_to_csv_row(future.result())
                    except Exception as exc:
                        row = error_csv_row(domain, exc)
                    writer.writerow(row)
                    handle.flush()
                    progress.advance(row["domain"])
                    if not progress.enabled:
                        print(f"done: {row['domain']} ({row['confidence']})", file=sys.stderr, flush=True)
        finally:
            progress.stop()


def render(results, fmt: str) -> str:
    if fmt == "json":
        return json.dumps([result.to_dict() for result in results], ensure_ascii=False, indent=2)
    if fmt == "csv":
        return render_csv(results)
    return render_table(results)


def render_csv(results) -> str:
    import io

    stream = io.StringIO()
    writer = csv.DictWriter(stream, fieldnames=CSV_FIELDS)
    writer.writeheader()
    for result in results:
        writer.writerow(result_to_csv_row(result))
    return stream.getvalue()


def result_to_csv_row(result: ContactResult) -> dict:
    official_sources = [source.url for source in result.sources if source.source_type in {"official", "official_search_result"}]
    linkedin_sources = [source.url for source in result.sources if "linkedin.com" in source.url.lower()]
    third_party_sources = [
        source.url
        for source in result.sources
        if source.source_type.startswith("third_party") and "linkedin.com" not in source.url.lower()
    ]
    pdf_sources = [source.url for source in result.sources if source.source_type == "pdf"]
    return {
        "domain": result.domain,
        "editor_names": "; ".join(result.editor_names),
        "people_names": "; ".join(person.name for person in result.people),
        "people_roles": "; ".join(person.role for person in result.people),
        "editorial_emails": "; ".join(result.editorial_emails),
        "person_emails": "; ".join(result.person_emails),
        "pr_submission_emails": "; ".join(result.pr_submission_emails),
        "general_emails": "; ".join(result.general_emails),
        "confidence": result.confidence,
        "evidence_confidence": result.evidence_confidence,
        "contactability_score": result.contactability_score,
        "official_sources": "; ".join(official_sources),
        "linkedin_sources": "; ".join(linkedin_sources),
        "third_party_sources": "; ".join(third_party_sources),
        "pdf_sources": "; ".join(pdf_sources),
        "sources": "; ".join(source.url for source in result.sources),
        "source_types": "; ".join(sorted({source.source_type for source in result.sources})),
        "ai_review": json.dumps(result.ai_review, ensure_ascii=False) if result.ai_review else "",
        "notes": "; ".join(result.notes),
        "pipeline": "; ".join(f"{event.stage}:{event.status}:{event.message}" for event in result.pipeline_events),
        "error": "",
    }


def error_csv_row(domain: str, exc: Exception) -> dict:
    row = {field: "" for field in CSV_FIELDS}
    row.update({"domain": domain, "confidence": "Low", "evidence_confidence": "Low", "contactability_score": 0, "error": str(exc)})
    return row


def render_table(results) -> str:
    blocks = []
    for result in results:
        lines = [
            f"Domain: {result.domain}",
            f"Confidence: {result.confidence}",
            f"Evidence Confidence: {result.evidence_confidence}",
            f"Contactability Score: {result.contactability_score}",
            f"Editor Name: {join_or_dash(result.editor_names)}",
            f"Editorial Email: {join_or_dash(result.editorial_emails)}",
            f"Person Email: {join_or_dash(result.person_emails)}",
        ]
        if result.ai_review:
            lines.append("AI Review:")
            best_type = result.ai_review.get("best_contact_type", "-")
            contacts = result.ai_review.get("best_contacts", [])
            action = result.ai_review.get("recommended_next_action", "")
            lines.append(f"  - Best Contact Type: {best_type}")
            lines.append(f"  - Best Contacts: {join_or_dash(str(item) for item in contacts)}")
            if action:
                lines.append(f"  - Next Action: {action}")
        if result.people:
            lines.append("People:")
            for person in result.people[:12]:
                role = f" - {person.role}" if person.role else ""
                lines.append(f"  - {person.name}{role} ({person.confidence}) {person.source_url}")
        if result.sources:
            lines.append("Sources:")
            for source in result.sources[:15]:
                label = f" [{source.source_type}]"
                title = f" - {source.title}" if source.title else ""
                lines.append(f"  -{label} {source.url}{title}")
        if result.notes:
            lines.append("Notes:")
            for note in result.notes[:8]:
                lines.append(f"  - {note}")
        if result.pipeline_events:
            lines.append("Pipeline:")
            for event in result.pipeline_events:
                detail = f" - {event.message}" if event.message else ""
                lines.append(f"  - {event.stage}: {event.status} ({event.duration_ms}ms){detail}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def join_or_dash(items: Iterable[str]) -> str:
    values = list(items)
    return "; ".join(values) if values else "-"


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
