import os
import unittest


os.environ.setdefault("OPENROUTER_API_KEY", "test-key")

from models.document_entities import Diagram, Edge
from utils.json_response_parser import parse_json
from validators.workflow_topology_validator import validate_workflow


class JsonResponseParserTests(unittest.TestCase):
    def test_finds_valid_json_after_bracketed_prefix(self):
        self.assertEqual(
            parse_json('note [draft] {"value": 1}'),
            {"value": 1},
        )

    def test_reads_fenced_json(self):
        self.assertEqual(
            parse_json('```json\n{"value": 1}\n```'),
            {"value": 1},
        )


class WorkflowTopologyTests(unittest.TestCase):
    def test_unknown_edge_endpoint_invalidates_topology(self):
        diagram = Diagram(
            "d",
            1,
            nodes=["start", "end"],
            edges=[
                Edge("start", "undeclared"),
                Edge("undeclared", "end"),
            ],
        )

        report = validate_workflow(diagram)

        self.assertFalse(report["edges_reference_known_nodes"])
        self.assertFalse(report["all_connected"])
        self.assertIn("undeclared", report["invalid_edge_endpoints"])
        self.assertLess(report["validation_score"], 1.0)

    def test_valid_start_to_end_workflow_scores_full_marks(self):
        diagram = Diagram(
            "d",
            1,
            nodes=["start", "review", "end"],
            edges=[
                Edge("start", "review"),
                Edge("review", "end"),
            ],
        )

        report = validate_workflow(diagram)

        self.assertTrue(report["has_start_to_end_path"])
        self.assertEqual(report["validation_score"], 1.0)

    def test_arabic_start_to_end_path_is_detected(self):
        diagram = Diagram(
            "d",
            1,
            nodes=["البداية", "مراجعة", "النهاية"],
            edges=[
                Edge("البداية", "مراجعة"),
                Edge("مراجعة", "النهاية"),
            ],
        )

        report = validate_workflow(diagram)

        self.assertTrue(report["has_start_to_end_path"])
        self.assertEqual(report["validation_score"], 1.0)

    def test_loop_through_branching_decision_is_allowed(self):
        diagram = Diagram(
            "d",
            1,
            nodes=["start", "approved?", "end"],
            edges=[
                Edge("start", "approved?"),
                Edge("approved?", "start", "no"),
                Edge("approved?", "end", "yes"),
            ],
        )

        report = validate_workflow(diagram)

        self.assertTrue(report["no_invalid_cycles"])
        self.assertEqual(report["validation_score"], 1.0)

    def test_closed_cycle_is_reported(self):
        diagram = Diagram(
            "d",
            1,
            nodes=["review", "revision"],
            edges=[
                Edge("review", "revision"),
                Edge("revision", "review"),
            ],
        )

        report = validate_workflow(diagram)

        self.assertFalse(report["no_invalid_cycles"])
        self.assertTrue(report["invalid_cycles"])
        self.assertLess(report["validation_score"], 1.0)


if __name__ == "__main__":
    unittest.main()
