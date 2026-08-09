import sys
from pathlib import Path

import pythoncom
import pywintypes
import win32com.client

WD_FORMAT_PDF = 17
ERROR_NO_LOGON_SESSION = -2147023584  # 0x80070520
ERROR_OPERATION_UNAVAILABLE = -2147221021  # 0x800401E3


def convert_docx_to_pdf(source_path: str, destination_path: str) -> None:
    pythoncom.CoInitializeEx(pythoncom.COINIT_APARTMENTTHREADED)
    word = None
    document = None
    try:
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        document = word.Documents.Open(source_path, ReadOnly=True)
        document.SaveAs(destination_path, FileFormat=WD_FORMAT_PDF)
    finally:
        if document is not None:
            document.Close(SaveChanges=False)
        if word is not None:
            word.Quit()
        pythoncom.CoUninitialize()


def main() -> int:
    if len(sys.argv) != 3:
        print(
            "Usage: docx_to_pdf_worker.py <source.docx> <destination.pdf>",
            file=sys.stderr,
        )
        return 2

    source_path = Path(sys.argv[1]).resolve()
    destination_path = Path(sys.argv[2]).resolve()
    destination_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        convert_docx_to_pdf(str(source_path), str(destination_path))
    except pywintypes.com_error as error:
        code = error.args[0] if error.args else None
        if code in (ERROR_NO_LOGON_SESSION, ERROR_OPERATION_UNAVAILABLE):
            print(
                "تعذّر تشغيل Microsoft Word لتحويل ملف الوورد: جلسة تسجيل الدخول "
                "الحالية غير صالحة أو انتهت (logon session terminated). أغلِق "
                "المحرّر/الطرفية بالكامل وأعد فتحه من جلسة تفاعلية جديدة، أو شغّل "
                "التطبيق عبر start_app.cmd، ثم أعد المحاولة.",
                file=sys.stderr,
            )
            return 3
        raise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
