import unittest

from editor_contact.anti_bot import is_block_page, parse_retry_after


class AntiBotTest(unittest.TestCase):
    def test_detects_cloudflare_challenge(self):
        html = """
        <html>
          <title>Just a moment...</title>
          <body>Checking your browser before accessing the site.</body>
        </html>
        """
        blocked, reason = is_block_page(html, 200)

        self.assertTrue(blocked)
        self.assertIn("checking your browser", reason)

    def test_parse_retry_after_seconds(self):
        self.assertEqual(parse_retry_after("60"), 60.0)


if __name__ == "__main__":
    unittest.main()
