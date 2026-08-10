import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


os.environ.setdefault("OPENROUTER_API_KEY", "test-key")


sys.modules.setdefault("fitz", types.ModuleType("fitz"))
pil_stub = types.ModuleType("PIL")
pil_stub.Image = Mock()
sys.modules.setdefault("PIL", pil_stub)
from services import document_page_renderer as renderer


class RendererPathTests(unittest.TestCase):
    def test_same_filename_gets_isolated_output_directories(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(renderer, "OUTPUT_DIR", Path(directory)):
                first = renderer._prepare_output_directory("same-name.pdf")
                second = renderer._prepare_output_directory("same-name.pdf")

        self.assertNotEqual(first, second)
        self.assertEqual(first.parent, second.parent)

    def test_docx_conversion_uses_isolated_pdf_paths(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "same-name.docx"
            source.write_bytes(b"placeholder")

            def fake_convert(source_path, destination_path):
                Path(destination_path).write_bytes(b"%PDF")

            with (
                patch.object(renderer, "TEMP_DIR", Path(directory)),
                patch.object(
                    renderer,
                    "_convert_docx_to_pdf",
                    side_effect=fake_convert,
                ),
            ):
                first = renderer._ensure_pdf(str(source))
                second = renderer._ensure_pdf(str(source))

        self.assertNotEqual(first, second)
        self.assertTrue(first.endswith(".pdf"))
        self.assertTrue(second.endswith(".pdf"))

    def test_unsupported_extension_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unsupported file type"):
            renderer._ensure_pdf("notes.txt")


if __name__ == "__main__":
    unittest.main()
