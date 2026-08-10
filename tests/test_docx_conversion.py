import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


os.environ.setdefault("OPENROUTER_API_KEY", "test-key")

from services import document_page_renderer as renderer


class FindSofficeTests(unittest.TestCase):
    def test_environment_override_wins(self):
        with tempfile.NamedTemporaryFile(suffix=".exe", delete=False) as handle:
            override = handle.name
        self.addCleanup(os.unlink, override)

        with patch.dict(os.environ, {"SOFFICE_PATH": override}):
            self.assertEqual(renderer.find_soffice(), override)

    def test_missing_override_is_not_silently_replaced(self):
        with patch.dict(os.environ, {"SOFFICE_PATH": "/nowhere/soffice"}):
            self.assertIsNone(renderer.find_soffice())

    def test_falls_back_to_path_lookup(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(
            renderer.shutil, "which", side_effect=["/usr/bin/soffice", None]
        ):
            self.assertEqual(renderer.find_soffice(), "/usr/bin/soffice")

    def test_returns_none_when_libreoffice_is_absent(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(
            renderer.shutil, "which", return_value=None
        ), patch.object(renderer, "_SOFFICE_CANDIDATES", ()):
            self.assertIsNone(renderer.find_soffice())


class ConvertDocxTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.destination = Path(self._temporary.name) / "out.pdf"
        self.addCleanup(self._temporary.cleanup)

    def test_missing_libreoffice_explains_what_to_do(self):
        with patch.object(renderer, "find_soffice", return_value=None):
            with self.assertRaises(RuntimeError) as caught:
                renderer._convert_docx_to_pdf("a.docx", self.destination)

        self.assertIn("LibreOffice", str(caught.exception))

    def _run_conversion(self, produces_pdf: bool, returncode: int = 0):
        def fake_run(command, **kwargs):
            outdir = Path(command[command.index("--outdir") + 1])
            if produces_pdf:
                (outdir / "a.pdf").write_bytes(b"%PDF-1.4 fake")
            return subprocess.CompletedProcess(
                command, returncode, stdout="", stderr="boom"
            )

        with patch.object(
            renderer, "find_soffice", return_value="soffice"
        ), patch.object(renderer.subprocess, "run", side_effect=fake_run) as run:
            renderer._convert_docx_to_pdf("a.docx", self.destination)
        return run

    def test_converted_pdf_lands_at_the_requested_path(self):
        self._run_conversion(produces_pdf=True)

        self.assertTrue(self.destination.exists())
        self.assertEqual(self.destination.read_bytes(), b"%PDF-1.4 fake")

    def test_conversion_runs_headless_with_a_private_profile(self):
        run = self._run_conversion(produces_pdf=True)
        command = run.call_args.args[0]

        self.assertIn("--headless", command)
        self.assertIn("--convert-to", command)
        self.assertEqual(command[command.index("--convert-to") + 1], "pdf")
        self.assertTrue(
            any(part.startswith("-env:UserInstallation=") for part in command)
        )

    def test_conversion_is_bounded_by_a_timeout(self):
        run = self._run_conversion(produces_pdf=True)

        self.assertEqual(
            run.call_args.kwargs["timeout"],
            renderer._DOCX_CONVERSION_TIMEOUT_SECONDS,
        )
        self.assertFalse(run.call_args.kwargs["check"])

    def test_no_output_file_is_an_error_even_on_exit_code_zero(self):
        # LibreOffice reports success while writing nothing often enough that
        # the exit code alone cannot be trusted.
        with patch.object(
            renderer, "find_soffice", return_value="soffice"
        ), patch.object(
            renderer.subprocess,
            "run",
            return_value=subprocess.CompletedProcess([], 0, "", "no filter"),
        ):
            with self.assertRaisesRegex(RuntimeError, "could not convert"):
                renderer._convert_docx_to_pdf("a.docx", self.destination)

    def test_staging_directory_is_cleaned_up(self):
        before = set(renderer.TEMP_DIR.iterdir())
        self._run_conversion(produces_pdf=True)
        self.assertEqual(set(renderer.TEMP_DIR.iterdir()), before)

    @unittest.skipUnless(sys.platform == "win32", "Windows-only flag")
    def test_no_console_window_on_windows(self):
        run = self._run_conversion(produces_pdf=True)
        self.assertEqual(
            run.call_args.kwargs["creationflags"],
            subprocess.CREATE_NO_WINDOW,
        )


if __name__ == "__main__":
    unittest.main()
