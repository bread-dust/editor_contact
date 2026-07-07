import unittest

from editor_contact.ai import classify_nav_links, extract_anchor_links, normalize_review, parse_ai_json


class FakeAIClient:
    def json_chat(self, system, user, max_tokens=1200):
        return {
            "links": [
                {"url": "/contact", "tier": "P1"},
                {"url": "https://example.com/advertise", "tier": "P3"},
                {"url": "https://linkedin.com/company/example", "tier": "P1"},
                {"url": "https://example.com/privacy", "tier": "SKIP"},
            ]
        }


class AITest(unittest.TestCase):
    def test_parse_ai_json_from_markdown_block(self):
        parsed = parse_ai_json('```json\n{"ok": true}\n```')

        self.assertEqual(parsed, {"ok": True})

    def test_extract_anchor_links_keeps_same_domain_links(self):
        html = """
        <nav>
          <a href="/kontakt">Kontakt</a>
          <a href="https://example.com/werbung">Werbung</a>
          <a href="https://linkedin.com/company/example">LinkedIn</a>
          <a href="mailto:editor@example.com">Email</a>
        </nav>
        """

        links = extract_anchor_links(html, "https://example.com", "example.com")

        self.assertEqual(
            [link["url"] for link in links],
            ["https://example.com/kontakt", "https://example.com/werbung"],
        )
        self.assertEqual(links[0]["text"], "Kontakt")

    def test_normalize_review_limits_to_known_shape(self):
        review = normalize_review(
            {
                "best_contact_type": "Editorial",
                "best_contacts": ["editor@example.com", "Jane Smith"],
                "recommended_next_action": "Use the editor email.",
                "manual_review_needed": "",
                "risk_notes": ["official source only"],
            }
        )

        self.assertEqual(review["best_contact_type"], "editorial")
        self.assertEqual(review["best_contacts"], ["editor@example.com", "Jane Smith"])
        self.assertFalse(review["manual_review_needed"])

    def test_classify_nav_links_normalizes_ai_relative_urls(self):
        html = '<a href="/contact">Contact</a><a href="/advertise">Advertise</a>'

        urls = classify_nav_links("example.com", html, "https://example.com", FakeAIClient())

        self.assertEqual(urls, ["https://example.com/contact", "https://example.com/advertise"])


if __name__ == "__main__":
    unittest.main()
