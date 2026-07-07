import argparse
import csv
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from editor_contact.cli import CSV_FIELDS, ProgressReporter, error_csv_row, result_to_csv_row, should_enable_progress
from editor_contact.core.config import AppConfig
from editor_contact.pipeline import ContactResearchPipeline


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run editor-contact in a safer domain-by-domain batch mode.")
    parser.add_argument("--input", required=True, help="Text file with one domain per line.")
    parser.add_argument("--output", required=True, help="CSV output path.")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-pages", type=int, default=6)
    parser.add_argument("--timeout", type=int, default=5)
    parser.add_argument("--max-search-results", type=int, default=12)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--ai-nav", action="store_true")
    parser.add_argument("--ai-review", action="store_true")
    parser.add_argument("--no-progress", action="store_true", help="Disable terminal progress animation.")
    args = parser.parse_args(argv)

    domains = [
        line.strip()
        for line in Path(args.input).read_text("utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]

    out_path = Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    progress = ProgressReporter(
        total=len(domains),
        enabled=should_enable_progress(args.no_progress),
        stream=sys.stderr,
    )
    with out_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        progress.start()
        try:
            with ThreadPoolExecutor(max_workers=args.workers) as pool:
                futures = {
                    pool.submit(run_one, domain, args): domain
                    for domain in domains
                }
                for future in as_completed(futures):
                    row = future.result()
                    writer.writerow(row)
                    handle.flush()
                    progress.advance(row["domain"])
                    if not progress.enabled:
                        print(f"done: {row['domain']} ({row['confidence']})", file=sys.stderr, flush=True)
        finally:
            progress.stop()


def run_one(domain, args):
    config = AppConfig.from_env()
    config.max_pages = args.max_pages
    config.timeout = args.timeout
    config.max_retries = 1
    config.browser_fallback = not args.no_browser
    config.ai_nav = args.ai_nav
    config.ai_review = args.ai_review
    config.max_search_results = args.max_search_results
    try:
        result = ContactResearchPipeline(config).run(domain)
        return result_to_csv_row(result)
    except Exception as exc:
        return error_csv_row(domain, exc)


if __name__ == "__main__":
    main()
