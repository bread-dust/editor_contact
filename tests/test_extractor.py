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
            <a href="mailto:jane.smith@example.com">jane.smith@example.com</a>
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
                "Communications Director editor@example.com jane.smith@example.com "
                "press@example.com info@example.com"
            ),
            title="About Example",
        )

        result = Extractor().analyze_pages("example.com", [page])

        self.assertIn("editor@example.com", result.editorial_emails)
        self.assertIn("jane.smith@example.com", result.person_emails)
        self.assertNotIn("press@example.com", result.pr_submission_emails)
        self.assertEqual(result.pr_submission_emails, [])
        self.assertNotIn("info@example.com", result.general_emails)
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

    def test_ignores_generic_official_mailboxes(self):
        page = Page(
            url="https://example.com/contact",
            status=200,
            final_url="https://example.com/contact",
            html="Contact us at info@example.com or support@example.com.",
            text="Contact us at info@example.com or support@example.com.",
            title="Contact",
        )

        result = Extractor().analyze_pages("example.com", [page])

        self.assertEqual(result.editorial_emails, [])
        self.assertEqual(result.person_emails, [])
        self.assertEqual(result.pr_submission_emails, [])
        self.assertEqual(result.general_emails, [])

    def test_extracts_people_from_json_ld(self):
        html = """
        <html>
          <head>
            <script type="application/ld+json">
            {
              "@context": "https://schema.org",
              "@type": "Article",
              "author": {
                "@type": "Person",
                "name": "Maya Chen",
                "jobTitle": "Senior Editor",
                "email": "maya.chen@example.com"
              },
              "editor": {
                "@type": "Person",
                "name": "Liam Stone",
                "jobTitle": "Managing Editor"
              }
            }
            </script>
          </head>
        </html>
        """
        page = Page(
            url="https://example.com/article",
            status=200,
            final_url="https://example.com/article",
            html=html,
            text="",
            title="Article",
        )

        result = Extractor().analyze_pages("example.com", [page])

        self.assertIn("Maya Chen", [person.name for person in result.people])
        self.assertIn("Liam Stone", result.editor_names)
        self.assertIn("maya.chen@example.com", result.person_emails)

    def test_extracts_meta_author(self):
        html = '<meta name="author" content="Nora Patel">'
        page = Page(
            url="https://example.com/post",
            status=200,
            final_url="https://example.com/post",
            html=html,
            text="",
            title="Post",
        )

        result = Extractor().analyze_pages("example.com", [page])

        self.assertIn("Nora Patel", [person.name for person in result.people])

    def test_extracts_person_from_author_block(self):
        html = """
        <div class="author bio">
          <span>Written by Olivia Hart</span>
          <span>Associate Editor</span>
          <a href="mailto:olivia.hart@example.com">olivia.hart@example.com</a>
        </div>
        """
        page = Page(
            url="https://example.com/post",
            status=200,
            final_url="https://example.com/post",
            html=html,
            text="Written by Olivia Hart Associate Editor olivia.hart@example.com",
            title="Post",
        )

        result = Extractor().analyze_pages("example.com", [page])

        self.assertIn("Olivia Hart", result.editor_names)
        self.assertIn("olivia.hart@example.com", result.person_emails)

    def test_filters_image_asset_false_positive_emails(self):
        text = "image-card@2x-card.jpg real contact@yodabbadabba.comFOLLOW UScontact@yodabbadabba.com"

        emails = extract_emails(text)

        self.assertNotIn("image-card@2x-card.jp", emails)
        self.assertIn("contact@yodabbadabba.com", emails)


if __name__ == "__main__":
    unittest.main()
