import sys
import types
import unittest
from unittest.mock import Mock, patch


# The worker talks to Word through COM. Stubbing the whole win32 surface keeps
# the test runnable without Word installed, and without the real pythoncom
# whose partial stub used to break collection for the entire suite.
pythoncom_stub = types.ModuleType("pythoncom")
pythoncom_stub.COINIT_APARTMENTTHREADED = 2
pythoncom_stub.CoInitializeEx = Mock()
pythoncom_stub.CoUninitialize = Mock()

pywintypes_stub = types.ModuleType("pywintypes")


class _ComError(Exception):
    pass


pywintypes_stub.com_error = _ComError

win32com_stub = types.ModuleType("win32com")
win32com_client_stub = types.ModuleType("win32com.client")
win32com_client_stub.DispatchEx = Mock()
win32com_stub.client = win32com_client_stub

with patch.dict(
    sys.modules,
    {
        "pythoncom": pythoncom_stub,
        "pywintypes": pywintypes_stub,
        "win32com": win32com_stub,
        "win32com.client": win32com_client_stub,
    },
):
    from services import docx_to_pdf_worker as worker


class DocxWorkerTests(unittest.TestCase):
    def setUp(self):
        worker.pythoncom.CoInitializeEx.reset_mock()
        worker.pythoncom.CoUninitialize.reset_mock()
        worker.win32com.client.DispatchEx.reset_mock()
        worker.win32com.client.DispatchEx.side_effect = None
        worker.win32com.client.DispatchEx.return_value = Mock()

    def test_worker_uses_sta_com_apartment(self):
        worker.convert_docx_to_pdf("source.docx", "destination.pdf")

        worker.pythoncom.CoInitializeEx.assert_called_once_with(
            worker.pythoncom.COINIT_APARTMENTTHREADED
        )
        worker.pythoncom.CoUninitialize.assert_called_once_with()

    def test_worker_saves_as_pdf(self):
        word = worker.win32com.client.DispatchEx.return_value

        worker.convert_docx_to_pdf("source.docx", "destination.pdf")

        word.Documents.Open.assert_called_once_with("source.docx", ReadOnly=True)
        word.Documents.Open.return_value.SaveAs.assert_called_once_with(
            "destination.pdf",
            FileFormat=worker.WD_FORMAT_PDF,
        )

    def test_worker_closes_word_and_document(self):
        word = worker.win32com.client.DispatchEx.return_value

        worker.convert_docx_to_pdf("source.docx", "destination.pdf")

        word.Documents.Open.return_value.Close.assert_called_once_with(
            SaveChanges=False
        )
        word.Quit.assert_called_once_with()

    def test_worker_uninitializes_com_after_failure(self):
        worker.win32com.client.DispatchEx.side_effect = RuntimeError("Word failed")

        with self.assertRaisesRegex(RuntimeError, "Word failed"):
            worker.convert_docx_to_pdf("source.docx", "destination.pdf")

        worker.pythoncom.CoUninitialize.assert_called_once_with()

    def test_worker_quits_word_when_opening_fails(self):
        word = worker.win32com.client.DispatchEx.return_value
        word.Documents.Open.side_effect = RuntimeError("cannot open")

        with self.assertRaisesRegex(RuntimeError, "cannot open"):
            worker.convert_docx_to_pdf("source.docx", "destination.pdf")

        word.Quit.assert_called_once_with()
        worker.pythoncom.CoUninitialize.assert_called_once_with()

    def test_main_rejects_wrong_argument_count(self):
        with patch.object(sys, "argv", ["docx_to_pdf_worker.py"]):
            self.assertEqual(worker.main(), 2)

    def test_main_reports_dead_logon_session(self):
        error = _ComError(worker.ERROR_NO_LOGON_SESSION)

        with patch.object(
            worker, "convert_docx_to_pdf", side_effect=error
        ), patch.object(
            sys, "argv", ["docx_to_pdf_worker.py", "a.docx", "b.pdf"]
        ), patch(
            "pathlib.Path.mkdir"
        ):
            self.assertEqual(worker.main(), 3)

    def test_main_reraises_other_com_errors(self):
        error = _ComError(-1)

        with patch.object(
            worker, "convert_docx_to_pdf", side_effect=error
        ), patch.object(
            sys, "argv", ["docx_to_pdf_worker.py", "a.docx", "b.pdf"]
        ), patch(
            "pathlib.Path.mkdir"
        ):
            with self.assertRaises(_ComError):
                worker.main()

    def test_main_succeeds(self):
        with patch.object(worker, "convert_docx_to_pdf"), patch.object(
            sys, "argv", ["docx_to_pdf_worker.py", "a.docx", "b.pdf"]
        ), patch("pathlib.Path.mkdir"):
            self.assertEqual(worker.main(), 0)


if __name__ == "__main__":
    unittest.main()
