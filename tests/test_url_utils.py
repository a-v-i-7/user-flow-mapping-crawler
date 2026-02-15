import unittest

from crawler.url_utils import canonicalize, detect_page_type, detect_spa_routing, detect_url_template


class UrlUtilsTests(unittest.TestCase):
    def test_canonicalize_strips_tracking(self) -> None:
        got = canonicalize("http://WWW.Example.com/path/?utm_source=x&a=1&fbclid=abc")
        self.assertEqual(got, "http://example.com/path?a=1")

    def test_template_detection(self) -> None:
        self.assertEqual(detect_url_template("https://x.com/product/123"), "/product/{id}")
        self.assertEqual(
            detect_url_template("https://x.com/user/123e4567-e89b-12d3-a456-426614174000"),
            "/user/{id}",
        )
        self.assertIsNone(detect_url_template("https://x.com/about"))

    def test_page_type(self) -> None:
        self.assertEqual(detect_page_type("https://x.com/"), "homepage")
        self.assertEqual(detect_page_type("https://x.com/blog/abc"), "article")
        self.assertEqual(detect_page_type("https://x.com/checkout"), "checkout")

    def test_spa_detection(self) -> None:
        seen = [
            "https://x.com/#/products",
            "https://x.com/#/cart",
            "https://x.com/#/checkout",
        ]
        self.assertTrue(detect_spa_routing(seen))


if __name__ == "__main__":
    unittest.main()
