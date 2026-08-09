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
docx2pdf_stub = types.ModuleType("docx2pdf")
docx2pdf_stub.convert = Mock()
sys.modules.setdefault("docx2pdf", docx2pdf_stub)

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

    def test_windows_docx_conversion_runs_isolated_worker(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(renderer.sys, "platform", "win32"),
            patch.object(renderer.subprocess, "run") as run,
        ):
            run.return_value = Mock(returncode=0, stdout="", stderr="")
            destination = Path(directory) / "converted.pdf"
            renderer._convert_docx_to_pdf("source.docx", destination)

        args, kwargs = run.call_args
        self.assertEqual(args[0][0], sys.executable)
        self.assertEqual(Path(args[0][1]), renderer._DOCX_WORKER_PATH)
        self.assertEqual(args[0][2], "source.docx")
        self.assertEqual(Path(args[0][3]), destination)
        self.assertEqual(
            kwargs["timeout"],
            renderer._DOCX_CONVERSION_TIMEOUT_SECONDS,
        )
        self.assertFalse(kwargs["check"])

    def test_windows_docx_conversion_reports_worker_failure(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(renderer.sys, "platform", "win32"),
            patch.object(renderer.subprocess, "run") as run,
        ):
            run.return_value = Mock(
                returncode=1,
                stdout="",
                stderr="Word conversion failed",
            )
            with self.assertRaisesRegex(
                RuntimeError,
                "Word conversion failed",
            ):
                renderer._convert_docx_to_pdf(
                    "source.docx",
                    Path(directory) / "converted.pdf",
                )


if __name__ == "__main__":
    unittest.main()
