import unittest

from editor_contact.extractor import Extractor
from editor_contact.models import ContactResult, Source
from editor_contact.search import SearchClient


class SearchOptimizationTest(unittest.TestCase):
    def test_split_candidates_keeps_official_urls_for_recrawl(self):
        client = SearchClient(timeout=1)
        sources = [
            Source(url="https://example.com/about", title="About", source_type="search"),
            Source(url="https://www.linkedin.com/company/example", title="Example LinkedIn", source_type="search"),
            Source(url="https://example.com/media-kit.pdf", title="Media kit", source_type="search"),
        ]

        official, weak = client.split_candidates("example.com", sources)

        self.assertEqual([source.url for source in official], ["https://example.com/about"])
        self.assertEqual({source.source_type for source in weak}, {"third_party_profile", "pdf"})

    def test_third_party_clues_do_not_add_emails(self):
        result = ContactResult(domain="example.com")
        clue = Source(
            url="https://www.linkedin.com/in/jane-smith",
            title="Jane Smith - Managing Editor - Example",
            source_type="third_party_profile",
            snippet="Jane Smith is Managing Editor. Email jane@example.com",
        )

        Extractor().merge_search_clues(result, [clue])

        self.assertEqual(result.general_emails, [])
        self.assertEqual(result.editorial_emails, [])
        self.assertEqual(result.pr_submission_emails, [])
        self.assertIn("Jane Smith", [person.name for person in result.people])


if __name__ == "__main__":
    unittest.main()
