import unittest
from unittest.mock import patch

from editor_contact.cli import result_to_csv_row, should_enable_progress
from editor_contact.models import ContactResult, Person, Source


class CliOutputTest(unittest.TestCase):
    def test_csv_row_splits_source_types_and_scores(self):
        result = ContactResult(
            domain="example.com",
            editor_names=["Jane Smith"],
            editorial_emails=["editor@example.com"],
            person_emails=["jane.smith@example.com"],
            pr_submission_emails=[],
            general_emails=[],
            people=[Person(name="Jane Smith", role="Managing Editor", source_url="https://example.com/about", confidence="High")],
            sources=[
                Source(url="https://example.com/about", source_type="official"),
                Source(url="https://www.linkedin.com/in/jane-smith", source_type="third_party_profile"),
                Source(url="https://example.com/media-kit.pdf", source_type="pdf"),
            ],
            confidence="High",
            evidence_confidence="High",
            contactability_score=100,
            ai_review={
                "best_contact_type": "editorial",
                "best_contacts": ["editor@example.com"],
                "recommended_next_action": "Use the editor email.",
                "manual_review_needed": False,
                "risk_notes": [],
            },
        )

        row = result_to_csv_row(result)

        self.assertEqual(row["contactability_score"], 100)
        self.assertIn("https://example.com/about", row["official_sources"])
        self.assertIn("linkedin.com", row["linkedin_sources"])
        self.assertIn("media-kit.pdf", row["pdf_sources"])
        self.assertIn("Jane Smith", row["people_names"])
        self.assertIn("jane.smith@example.com", row["person_emails"])
        self.assertIn("editorial", row["ai_review"])

    def test_progress_is_enabled_for_macos_tty(self):
        class TtyStream:
            def isatty(self):
                return True

        with patch("editor_contact.cli.platform.system", return_value="Darwin"):
            self.assertTrue(should_enable_progress(False, TtyStream()))

    def test_progress_can_be_disabled(self):
        class TtyStream:
            def isatty(self):
                return True

        with patch("editor_contact.cli.platform.system", return_value="Darwin"):
            self.assertFalse(should_enable_progress(True, TtyStream()))


if __name__ == "__main__":
    unittest.main()
