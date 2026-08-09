import io
import subprocess
import sys
import uuid
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import fitz
from PIL import Image
from docx2pdf import convert

from config import DPI, OUTPUT_DIR, TEMP_DIR
from utils.application_logger import get_logger

logger = get_logger(__name__)
_DOCX_WORKER_PATH = Path(__file__).with_name("docx_to_pdf_worker.py")
_DOCX_CONVERSION_TIMEOUT_SECONDS = 180

MIN_DIAGRAM_WIDTH = 600
MIN_DIAGRAM_HEIGHT = 300
MIN_PLACED_WIDTH_POINTS = 150
ASPECT_TOLERANCE = 0.02


@dataclass
class RenderedDocument:
    page_image_paths: list[str]
    page_texts: list[str] = field(default_factory=list)
    diagram_images_by_page: dict[int, list[str]] = field(default_factory=dict)


def render_document(file_path: str) -> RenderedDocument:
    pdf_file_path = _ensure_pdf(file_path)
    output_directory = _prepare_output_directory(pdf_file_path)

    source_pictures = _source_pictures(file_path)

    with fitz.open(pdf_file_path) as pdf_document:
        return RenderedDocument(
            page_image_paths=_render_pages(pdf_document, output_directory),
            page_texts=_extract_page_texts(pdf_document),
            diagram_images_by_page=_extract_diagram_images(
                pdf_document, output_directory, source_pictures
            ),
        )


def _source_pictures(file_path: str) -> list[dict]:
    if Path(file_path).suffix.lower() != ".docx":
        return []

    pictures = []

    with zipfile.ZipFile(file_path) as archive:
        for name in sorted(archive.namelist()):
            if not name.startswith("word/media/"):
                continue

            data = archive.read(name)
            try:
                with Image.open(io.BytesIO(data)) as picture:
                    width, height = picture.size
            except Exception:
                continue

            if width < MIN_DIAGRAM_WIDTH or height < MIN_DIAGRAM_HEIGHT:
                continue

            pictures.append(
                {"data": data, "width": width, "height": height, "used": False}
            )

    return pictures


def _sharper_source(
    source_pictures: list[dict],
    width: int,
    height: int,
) -> dict | None:
    if not source_pictures or not width or not height:
        return None

    target_ratio = width / height

    matches = [
        candidate
        for candidate in source_pictures
        if not candidate["used"]
        and candidate["width"] > width
        and abs(candidate["width"] / candidate["height"] - target_ratio) / target_ratio
        <= ASPECT_TOLERANCE
    ]

    # Two originals with the same shape cannot be told apart, and picking the
    # wrong one would put another diagram's content on this page.
    if len(matches) != 1:
        if matches:
            logger.info(
                "%d source pictures share the shape of the %dx%d diagram; "
                "keeping the copy embedded in the PDF",
                len(matches),
                width,
                height,
            )
        return None

    best = matches[0]
    best["used"] = True
    return best


def _ensure_pdf(file_path: str) -> str:
    document_path = Path(file_path)
    file_extension = document_path.suffix.lower()

    if file_extension == ".pdf":
        return file_path

    if file_extension == ".docx":
        pdf_file_path = TEMP_DIR / (
            f"{document_path.stem}_{uuid.uuid4().hex[:12]}.pdf"
        )

        _convert_docx_to_pdf(file_path, pdf_file_path)

        if not pdf_file_path.exists():
            raise RuntimeError("DOCX to PDF conversion failed.")

        return str(pdf_file_path)

    raise ValueError(f"Unsupported file type: {file_extension}")


def _convert_docx_to_pdf(file_path: str, pdf_file_path: Path) -> None:
    if sys.platform != "win32":
        convert(file_path, pdf_file_path)
        return

    completed = subprocess.run(
        [
            sys.executable,
            str(_DOCX_WORKER_PATH),
            str(file_path),
            str(pdf_file_path),
        ],
        capture_output=True,
        text=True,
        timeout=_DOCX_CONVERSION_TIMEOUT_SECONDS,
        creationflags=subprocess.CREATE_NO_WINDOW,
        check=False,
    )

    if completed.returncode != 0:
        details = completed.stderr.strip() or completed.stdout.strip()
        raise RuntimeError(
            f"DOCX to PDF worker failed with exit code "
            f"{completed.returncode}: {details}"
        )


def _prepare_output_directory(pdf_file_path: str) -> Path:
    output_directory = OUTPUT_DIR / (
        f"{Path(pdf_file_path).stem}_{uuid.uuid4().hex[:12]}"
    )
    output_directory.mkdir(parents=True, exist_ok=False)
    return output_directory


def _render_pages(pdf_document, output_directory: Path) -> list[str]:
    zoom = DPI / 72
    render_matrix = fitz.Matrix(zoom, zoom)

    rendered_image_paths = []

    for page_index, pdf_page in enumerate(pdf_document):
        page_pixmap = pdf_page.get_pixmap(matrix=render_matrix)
        output_image_path = output_directory / f"page_{page_index + 1}.png"
        page_pixmap.save(output_image_path)
        rendered_image_paths.append(str(output_image_path))

    return rendered_image_paths


def _extract_page_texts(pdf_document) -> list[str]:
    page_texts = []

    for pdf_page in pdf_document:
        try:
            page_texts.append(pdf_page.get_text("text"))
        except Exception:
            logger.exception("Could not extract native PDF text")
            page_texts.append("")

    return page_texts


def _extract_diagram_images(
    pdf_document,
    output_directory: Path,
    source_pictures: list[dict] | None = None,
) -> dict[int, list[str]]:
    source_pictures = source_pictures or []
    placements_by_page = {}
    pages_per_xref = defaultdict(set)

    for page_index, pdf_page in enumerate(pdf_document):
        placements = pdf_page.get_image_info(xrefs=True)
        placements_by_page[page_index] = placements
        for placement in placements:
            if placement.get("xref"):
                pages_per_xref[placement["xref"]].add(page_index)

    diagram_images_by_page = {}

    for page_index, placements in placements_by_page.items():
        saved_paths = []

        for order, placement in enumerate(placements, start=1):
            xref = placement.get("xref")
            if not xref or len(pages_per_xref[xref]) > 1:
                continue
            if not _is_diagram_sized(placement):
                continue

            image_path = output_directory / f"page_{page_index + 1}_diagram_{order}.png"
            sharper = _sharper_source(
                source_pictures, placement["width"], placement["height"]
            )
            saved = False

            if sharper is not None:
                try:
                    with Image.open(io.BytesIO(sharper["data"])) as picture:
                        picture.convert("RGB").save(image_path)
                    saved = True
                    logger.info(
                        "Page %d: diagram picture taken from the source file at %dx%d "
                        "instead of the %dx%d copy embedded in the PDF",
                        page_index + 1,
                        sharper["width"],
                        sharper["height"],
                        placement["width"],
                        placement["height"],
                    )
                except Exception:
                    sharper["used"] = False
                    logger.exception(
                        "Page %d: could not use the source picture, "
                        "falling back to the copy embedded in the PDF",
                        page_index + 1,
                    )

            if not saved:
                try:
                    extracted = pdf_document.extract_image(xref)
                    with Image.open(io.BytesIO(extracted["image"])) as picture:
                        picture.convert("RGB").save(image_path)
                except Exception:
                    logger.exception("Could not extract picture xref=%s, skipping", xref)
                    continue
            saved_paths.append(str(image_path))

        if saved_paths:
            diagram_images_by_page[page_index + 1] = saved_paths

    return diagram_images_by_page


def _is_diagram_sized(placement: dict) -> bool:
    left, _, right, _ = placement["bbox"]
    return (
        placement["width"] >= MIN_DIAGRAM_WIDTH
        and placement["height"] >= MIN_DIAGRAM_HEIGHT
        and (right - left) >= MIN_PLACED_WIDTH_POINTS
    )
