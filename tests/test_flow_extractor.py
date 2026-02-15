import unittest

from crawler.flow_extractor import _is_auth_path, _k_shortest_paths


class FlowExtractorTests(unittest.TestCase):
    def test_k_shortest_paths_prefers_meaningful_depth(self) -> None:
        nodes = {
            "a": {"page_type": "homepage", "url_canonical": "https://example.com/", "depth": 0, "url_template": "/"},
            "b": {"page_type": "category", "url_canonical": "https://example.com/cat", "depth": 1, "url_template": "/cat"},
            "c": {"page_type": "product", "url_canonical": "https://example.com/p/1", "depth": 2, "url_template": "/p/{id}"},
            "d": {"page_type": "checkout", "url_canonical": "https://example.com/checkout", "depth": 3, "url_template": "/checkout"},
            "e": {"page_type": "form", "url_canonical": "https://example.com/account/login", "depth": 2, "url_template": "/account/login"},
            "f": {"page_type": "other", "url_canonical": "https://example.com/travel", "depth": 1, "url_template": "/travel"},
        }
        adjacency = {
            "a": [
                {"from_page_id": "a", "to_page_id": "b", "final_weight": 0.9},
                {"from_page_id": "a", "to_page_id": "f", "final_weight": 0.95},
            ],
            "b": [
                {"from_page_id": "b", "to_page_id": "c", "final_weight": 0.9},
                {"from_page_id": "b", "to_page_id": "e", "final_weight": 0.95},
            ],
            "c": [{"from_page_id": "c", "to_page_id": "d", "final_weight": 0.9}],
            "e": [{"from_page_id": "e", "to_page_id": "d", "final_weight": 0.4}],
            "f": [{"from_page_id": "f", "to_page_id": "d", "final_weight": 0.2}],
        }

        paths = _k_shortest_paths(
            adjacency,
            start="a",
            target="d",
            nodes_by_id=nodes,
            max_depth=6,
            k_paths=2,
            min_edges=3,
        )

        self.assertGreaterEqual(len(paths), 1)
        self.assertEqual([edge["to_page_id"] for edge in paths[0]], ["b", "c", "d"])

    def test_auth_path_detection(self) -> None:
        self.assertTrue(_is_auth_path("https://example.com/account/login"))
        self.assertFalse(_is_auth_path("https://example.com/contact-us"))

    def test_k_shortest_paths_rejects_type_revisits(self) -> None:
        nodes = {
            "a": {"page_type": "homepage", "url_canonical": "https://example.com/", "depth": 0, "url_template": "/"},
            "b": {"page_type": "product_detail", "url_canonical": "https://example.com/p/1", "depth": 1, "url_template": "/p/{id}"},
            "c": {"page_type": "category", "url_canonical": "https://example.com/cat", "depth": 2, "url_template": "/cat"},
            "d": {"page_type": "product_detail", "url_canonical": "https://example.com/p/2", "depth": 3, "url_template": "/p/{id}"},
            "e": {"page_type": "checkout", "url_canonical": "https://example.com/checkout", "depth": 4, "url_template": "/checkout"},
        }
        adjacency = {
            "a": [{"from_page_id": "a", "to_page_id": "b", "final_weight": 0.9}],
            "b": [{"from_page_id": "b", "to_page_id": "c", "final_weight": 0.9}],
            "c": [{"from_page_id": "c", "to_page_id": "d", "final_weight": 0.9}],
            "d": [{"from_page_id": "d", "to_page_id": "e", "final_weight": 0.9}],
        }

        paths = _k_shortest_paths(
            adjacency,
            start="a",
            target="e",
            nodes_by_id=nodes,
            max_depth=8,
            k_paths=3,
            min_edges=3,
        )

        self.assertEqual(paths, [])


if __name__ == "__main__":
    unittest.main()
