import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch


os.environ.setdefault("OPENROUTER_API_KEY", "test-key")


dotenv_stub = types.ModuleType("dotenv")
dotenv_stub.load_dotenv = Mock()
renderer_stub = types.ModuleType("services.document_page_renderer")
renderer_stub.render_document = Mock()
qwen_stub = types.ModuleType("services.qwen_vl_service")
qwen_stub.extract_page_information = Mock()
diagram_region_stub = types.ModuleType("services.diagram_region")
diagram_region_stub.detect_region = Mock(return_value=None)
diagram_region_stub.prepare_for_vlm = Mock()
validator_stub = types.ModuleType("validators.workflow_topology_validator")
validator_stub.validate_workflow = Mock(return_value={"validation_score": 1.0})

sys.modules.setdefault("dotenv", dotenv_stub)
sys.modules.setdefault("services.document_page_renderer", renderer_stub)
sys.modules.setdefault("services.qwen_vl_service", qwen_stub)
sys.modules.setdefault("services.diagram_region", diagram_region_stub)
sys.modules.setdefault("validators.workflow_topology_validator", validator_stub)

import document_processing_pipeline as pipeline
from models.document_entities import Diagram, Document, Edge, Page, Paragraph
from storage import document_cache

sys.modules.pop("services.document_page_renderer", None)
if hasattr(sys.modules["services"], "document_page_renderer"):
    delattr(sys.modules["services"], "document_page_renderer")
sys.modules.pop("services.qwen_vl_service", None)
if hasattr(sys.modules["services"], "qwen_vl_service"):
    delattr(sys.modules["services"], "qwen_vl_service")
sys.modules.pop("validators.workflow_topology_validator", None)
validators_package = sys.modules.get("validators")
if (
    validators_package is not None
    and hasattr(validators_package, "workflow_topology_validator")
):
    delattr(validators_package, "workflow_topology_validator")


def populated_page(page_number: int) -> Page:
    return Page(
        page_number=page_number,
        image_path=f"page-{page_number}.png",
        paragraphs=[
            Paragraph(
                paragraph_id=f"p-{page_number}",
                page_number=page_number,
                text=f"content {page_number}",
            )
        ],
    )


class PipelineReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.rendered = SimpleNamespace(
            page_image_paths=["page-1.png", "page-2.png", "page-3.png"],
            diagram_images_by_page={},
        )

    def _common_patches(self):
        return (
            patch.object(pipeline, "render_document", return_value=self.rendered),
            patch.object(pipeline, "_load_page_prompt", return_value="prompt"),
            patch.object(pipeline.document_cache, "compute_cache_key", return_value="key"),
            patch.object(pipeline.document_cache, "load", return_value=None),
            patch.object(pipeline.document_cache, "save"),
            patch.object(pipeline, "EMPTY_PAGE_RETRIES", 2),
        )

    def test_failed_parallel_page_is_retried_and_included(self):
        calls = {}

        def process_page(image_path, page_number, page_read_prompt, **kwargs):
            calls[page_number] = calls.get(page_number, 0) + 1
            if page_number == 2 and calls[page_number] == 1:
                raise RuntimeError("transient provider failure")
            return populated_page(page_number)

        patches = self._common_patches()
        with patches[0], patches[1], patches[2], patches[3], patches[4] as save, patches[5]:
            with patch.object(pipeline, "_process_page", side_effect=process_page):
                result = pipeline.process_document("example.pdf")

        self.assertEqual(result.processed_pages, 3)
        self.assertEqual(result.failed_pages, [])
        self.assertEqual(
            [page.page_number for page in result.store.document.pages],
            [1, 2, 3],
        )
        self.assertEqual(calls[2], 2)
        save.assert_called_once()

    def test_persistent_failed_page_is_reported_and_not_cached(self):
        def process_page(image_path, page_number, page_read_prompt, **kwargs):
            if page_number == 2:
                raise RuntimeError("persistent provider failure")
            return populated_page(page_number)

        patches = self._common_patches()
        with patches[0], patches[1], patches[2], patches[3], patches[4] as save, patches[5]:
            with patch.object(pipeline, "_process_page", side_effect=process_page):
                result = pipeline.process_document("example.pdf")

        self.assertEqual(result.processed_pages, 2)
        self.assertEqual(result.failed_pages, [2])
        self.assertTrue(
            any("not cached" in warning for warning in result.warnings)
        )
        save.assert_not_called()

    def test_invalid_cache_is_ignored_and_rebuilt(self):
        patches = self._common_patches()
        with (
            patches[0],
            patches[1],
            patches[2],
            patch.object(
                pipeline.document_cache,
                "load",
                side_effect=ValueError("bad JSON"),
            ),
            patches[4] as save,
            patches[5],
            patch.object(
                pipeline,
                "_process_page",
                side_effect=lambda image_path, page_number, page_read_prompt, **kwargs:
                    populated_page(page_number),
            ),
        ):
            result = pipeline.process_document("example.pdf")

        self.assertEqual(result.processed_pages, 3)
        self.assertEqual(result.failed_pages, [])
        save.assert_called_once()

    def test_cache_hit_preserves_empty_page_warning(self):
        document = Document(
            document_name="cached",
            document_type="BRD",
            pages=[
                Page(1, "page-1.png"),
                Page(2, "page-2.png"),
                Page(3, "page-3.png"),
            ],
        )

        with (
            patch.object(pipeline, "_load_page_prompt", return_value="prompt"),
            patch.object(pipeline.document_cache, "compute_cache_key", return_value="key"),
            patch.object(pipeline.document_cache, "load", return_value=document),
            patch.object(pipeline, "render_document") as render,
        ):
            result = pipeline.process_document("example.pdf")

        self.assertEqual(
            result.warnings,
            [
                "loaded from cache",
                "Page 1: no content extracted",
                "Page 2: no content extracted",
                "Page 3: no content extracted",
            ],
        )
        render.assert_not_called()

    def test_empty_first_and_last_pages_are_retried(self):
        calls = {}

        def process_page(image_path, page_number, page_read_prompt, **kwargs):
            calls[page_number] = calls.get(page_number, 0) + 1
            if page_number in {1, 3} and calls[page_number] == 1:
                return Page(page_number, image_path)
            return populated_page(page_number)

        patches = self._common_patches()
        with patches[0], patches[1], patches[2], patches[3], patches[4] as save, patches[5]:
            with patch.object(pipeline, "_process_page", side_effect=process_page):
                result = pipeline.process_document("example.pdf")

        self.assertEqual(result.processed_pages, 3)
        self.assertEqual(result.failed_pages, [])
        self.assertEqual(result.warnings, [])
        self.assertEqual(calls[1], 2)
        self.assertEqual(calls[3], 2)
        save.assert_called_once()


class DocumentCacheTests(unittest.TestCase):
    def test_document_type_changes_cache_key(self):
        with tempfile.NamedTemporaryFile(delete=False) as source:
            source.write(b"document")
            source_path = source.name

        try:
            brd_key = document_cache.compute_cache_key(
                source_path,
                "prompt",
                "BRD",
            )
            prd_key = document_cache.compute_cache_key(
                source_path,
                "prompt",
                "PRD",
            )
        finally:
            Path(source_path).unlink()

        self.assertNotEqual(brd_key, prd_key)

    def test_atomic_save_round_trip(self):
        document = Document(
            document_name="sample",
            document_type="BRD",
            pages=[populated_page(1)],
        )

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(document_cache, "CACHE_DIR", Path(directory)):
                document_cache.save("cache-key", document)
                loaded = document_cache.load("cache-key")

                self.assertEqual(loaded, document)
                self.assertEqual(
                    list(Path(directory).glob("*.tmp")),
                    [],
                )


class PageSchemaTests(unittest.TestCase):
    def test_malformed_nested_items_are_skipped_without_losing_page(self):
        page = pipeline._build_page(
            {
                "paragraphs": [{}, {"text": "valid paragraph"}, "bad item"],
                "tables": [{"headers": ["A"], "rows": [["1"]]}, {"rows": "bad"}],
                "diagrams": [],
            },
            page_number=1,
            image_path="page.png",
        )

        self.assertEqual([item.text for item in page.paragraphs], ["valid paragraph"])
        self.assertEqual(len(page.tables), 1)

    def test_diagram_edges_with_undeclared_endpoints_are_skipped(self):
        page = pipeline._build_page(
            {
                "paragraphs": [],
                "tables": [],
                "diagrams": [{
                    "title": "workflow",
                    "diagram_type": "Flowchart",
                    "nodes": ["start", "end"],
                    "edges": [
                        ["start", "end", ""],
                        ["start", "undeclared", ""],
                    ],
                }],
            },
            page_number=1,
            image_path="page.png",
        )

        self.assertEqual(len(page.diagrams[0].edges), 1)
        self.assertEqual(page.diagrams[0].edges[0].target, "end")


class DiagramVotingTests(unittest.TestCase):
    def _variants(self, edges_by_run):
        return [
            {"nodes": ["start", "end"], "edges": edges}
            for edges in edges_by_run
        ]

    def test_one_off_edge_is_discarded(self):
        diagram = Diagram("d", 1, nodes=["start", "end"])
        variants = self._variants([
            [["start", "end", ""]],
            [],
            [],
            [],
            [],
        ])

        with patch.object(pipeline, "DIAGRAM_REFINE_RUNS", 5):
            pipeline._apply_voted_diagram(diagram, variants)

        self.assertEqual(diagram.edges, [])

    def test_majority_edge_is_confirmed(self):
        diagram = Diagram("d", 1, nodes=["start", "end"])
        variants = self._variants([
            [["start", "end", ""]],
            [["start", "end", ""]],
            [["start", "end", ""]],
            [],
            [],
        ])

        with patch.object(pipeline, "DIAGRAM_REFINE_RUNS", 5):
            pipeline._apply_voted_diagram(diagram, variants)

        self.assertEqual(len(diagram.edges), 1)
        self.assertFalse(diagram.edges[0].uncertain)

    def test_plurality_below_majority_is_marked_uncertain(self):
        diagram = Diagram("d", 1, nodes=["start", "end"])
        variants = self._variants([
            [["start", "end", ""]],
            [["start", "end", ""]],
            [],
            [],
            [],
        ])

        with patch.object(pipeline, "DIAGRAM_REFINE_RUNS", 5):
            pipeline._apply_voted_diagram(diagram, variants)

        self.assertEqual(len(diagram.edges), 1)
        self.assertTrue(diagram.edges[0].uncertain)

    def test_voting_never_creates_dangling_edge(self):
        diagram = Diagram(
            "d",
            1,
            nodes=["start", "end"],
            edges=[Edge("start", "end")],
        )
        variants = [
            {
                "nodes": ["start", "end"],
                "edges": [["start", "undeclared", ""]],
            }
            for _ in range(5)
        ]

        with patch.object(pipeline, "DIAGRAM_REFINE_RUNS", 5):
            pipeline._apply_voted_diagram(diagram, variants)

        self.assertEqual(diagram.edges, [])

    def test_voting_preserves_multiple_confirmed_branches(self):
        diagram = Diagram(
            "d",
            1,
            nodes=["decision", "approved", "rejected"],
        )
        variants = [
            {
                "nodes": ["decision", "approved", "rejected"],
                "edges": [
                    ["decision", "approved", ""],
                    ["decision", "rejected", ""],
                ],
            }
            for _ in range(5)
        ]

        with patch.object(pipeline, "DIAGRAM_REFINE_RUNS", 5):
            pipeline._apply_voted_diagram(diagram, variants)

        self.assertEqual(
            {(edge.source, edge.target) for edge in diagram.edges},
            {
                ("decision", "approved"),
                ("decision", "rejected"),
            },
        )

    def test_empty_vote_does_not_erase_initial_diagram(self):
        diagram = Diagram(
            "d",
            1,
            nodes=["التصنيف اليدوي والتوضيح", "بلاغ حرج؟"],
            edges=[Edge("التصنيف اليدوي والتوضيح", "بلاغ حرج؟")],
        )
        variants = [
            {"nodes": [], "edges": []}
            for _ in range(5)
        ]

        pipeline._apply_voted_diagram(diagram, variants)

        self.assertEqual(
            diagram.nodes,
            ["التصنيف اليدوي والتوضيح", "بلاغ حرج؟"],
        )
        self.assertEqual(len(diagram.edges), 1)

    def test_ocr_variants_share_node_votes(self):
        diagram = Diagram("d", 1)
        variants = [
            {
                "nodes": ["التصنيف اليدوي والتوضيح", "بلاغ حرج؟"],
                "edges": [
                    ["التصنيف اليدوي والتوضيح", "بلاغ حرج؟", ""],
                ],
            },
            {
                "nodes": ["التصنيف اليدوى والتوضيح", "بلاغ حرج؟"],
                "edges": [
                    ["التصنيف اليدوى والتوضيح", "بلاغ حرج؟", ""],
                ],
            },
            {
                "nodes": ["التصنيف اليدوي و التوضيح", "بلاغ حرج؟"],
                "edges": [
                    ["التصنيف اليدوي و التوضيح", "بلاغ حرج؟", ""],
                ],
            },
        ]

        pipeline._apply_voted_diagram(diagram, variants)

        self.assertEqual(len(diagram.nodes), 2)
        self.assertEqual(len(diagram.edges), 1)

if __name__ == "__main__":
    unittest.main()
