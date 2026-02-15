import unittest

from crawler.scorer import identify_global_nav_signatures


class ScorerTests(unittest.TestCase):
    def test_identify_global_nav_signatures(self) -> None:
        transitions: list[dict] = []
        for idx in range(10):
            transitions.append(
                {
                    "from_page_id": f"p{idx}",
                    "to_template": "/account/login",
                    "to_page_type": "form",
                    "anchor_text": "Login",
                    "dom_region": "header",
                    "link_type": "navigational",
                }
            )
        for idx in range(2):
            transitions.append(
                {
                    "from_page_id": f"p{idx}",
                    "to_template": "/checkout",
                    "to_page_type": "checkout",
                    "anchor_text": "Checkout",
                    "dom_region": "main",
                    "link_type": "transactional",
                }
            )

        signatures = identify_global_nav_signatures(
            transitions=transitions,
            total_pages=10,
            coverage_threshold=0.45,
        )

        self.assertIn(("/account/login", "login", "header"), signatures)
        self.assertNotIn(("/checkout", "checkout", "main"), signatures)


if __name__ == "__main__":
    unittest.main()
