import unittest

from crawler.validator import validate_output


class ValidatorTests(unittest.TestCase):
    def test_validator_reports_basic_issues(self) -> None:
        payload = {
            "flows": [
                {
                    "flow_id": "f1",
                    "type_sequence": ["other", "form"],
                    "steps": [
                        {"node_id": "n1", "depth": 3, "url_template": "/x"},
                        {"node_id": "n2", "depth": 1, "url_template": "/x"},
                    ],
                }
            ],
            "sink_nodes": [{"node_id": "n2", "page_type": "homepage"}],
        }
        warnings = validate_output(payload)
        self.assertTrue(any("consecutive" in w for w in warnings))
        self.assertTrue(any("entry type" in w for w in warnings))
        self.assertTrue(any("depth backstep" in w for w in warnings))
        self.assertTrue(any("homepage marked as sink" in w for w in warnings))


if __name__ == "__main__":
    unittest.main()
