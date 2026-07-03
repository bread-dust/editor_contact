import unittest

from editor_contact.extractor import Extractor
from editor_contact.models import Page
from editor_contact.utils import extract_emails


class ExtractorTest(unittest.TestCase):
    def test_extracts_editorial_and_press_contacts(self):
        html = """
        <html>
          <title>About Example</title>
          <body>
            <p>Jane Smith is our Managing Editor.</p>
            <p>Media Contact: John Public, Communications Director</p>
            <a href="mailto:editor@example.com">editor@example.com</a>
            <a href="mailto:press@example.com">press@example.com</a>
            <a href="mailto:info@example.com">info@example.com</a>
          </body>
        </html>
        """
        page = Page(
            url="https://example.com/about",
            status=200,
            final_url="https://example.com/about",
            html=html,
            text=(
                "Jane Smith is our Managing Editor. Media Contact: John Public, "
                "Communications Director editor@example.com press@example.com info@example.com"
            ),
            title="About Example",
        )

        result = Extractor().analyze_pages("example.com", [page])

        self.assertIn("editor@example.com", result.editorial_emails)
        self.assertIn("press@example.com", result.pr_submission_emails)
        self.assertIn("info@example.com", result.general_emails)
        self.assertIn("Jane Smith", result.editor_names)
        self.assertEqual(result.confidence, "High")
        self.assertEqual(result.evidence_confidence, "High")
        self.assertGreater(result.contactability_score, 0)

    def test_skips_blocked_pages(self):
        page = Page(
            url="https://example.com/contact",
            status=403,
            final_url="https://example.com/contact",
            html="Access denied. Contact support@example-waf.com",
            text="Access denied. Contact support@example-waf.com",
            blocked_reason="HTTP 403",
        )

        result = Extractor().analyze_pages("example.com", [page])

        self.assertEqual(result.general_emails, [])
        self.assertIn("blocked (HTTP 403)", result.notes[0])

    def test_filters_image_asset_false_positive_emails(self):
        text = "image-card@2x-card.jpg real contact@yodabbadabba.comFOLLOW UScontact@yodabbadabba.com"

        emails = extract_emails(text)

        self.assertNotIn("image-card@2x-card.jp", emails)
        self.assertIn("contact@yodabbadabba.com", emails)


if __name__ == "__main__":
    unittest.main()
