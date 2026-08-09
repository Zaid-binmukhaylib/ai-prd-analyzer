import hashlib
import json
import tempfile
from dataclasses import asdict
from pathlib import Path

from config import (
    CACHE_DIR,
    MODEL_NAME,
    CACHE_VERSION,
    DIAGRAM_REFINE_RUNS,
    DIAGRAM_TEMPERATURE,
    DPI,
    PREFERRED_PROVIDERS,
    TEMPERATURE,
)
from models.document_entities import (
    Document,
    Page,
    Paragraph,
    Table,
    Diagram,
    Edge,
    DiagramRegion,
)

_PROJECT_ROOT = Path(__file__).resolve().parents[1]


def compute_cache_key(
    file_path: str,
    page_read_prompt: str,
    document_type: str = "BRD",
) -> str:
    hasher = hashlib.sha256()

    with open(file_path, "rb") as file:
        for chunk in iter(lambda: file.read(8192), b""):
            hasher.update(chunk)

    hasher.update(page_read_prompt.encode("utf-8"))
    extraction_settings = {
        "cache_version": CACHE_VERSION,
        "diagram_refine_runs": DIAGRAM_REFINE_RUNS,
        "diagram_temperature": DIAGRAM_TEMPERATURE,
        "document_type": document_type,
        "dpi": DPI,
        "model": MODEL_NAME,
        "preferred_providers": PREFERRED_PROVIDERS,
        "temperature": TEMPERATURE,
    }
    hasher.update(
        json.dumps(extraction_settings, sort_keys=True).encode("utf-8")
    )
    hasher.update(source_fingerprint().encode("utf-8"))

    return hasher.hexdigest()


def load(cache_key: str) -> Document | None:
    cache_path = CACHE_DIR / f"{cache_key}.json"

    if not cache_path.exists():
        return None

    data = json.loads(cache_path.read_text(encoding="utf-8"))
    return _document_from_dict(data)


def save(cache_key: str, document: Document) -> None:
    cache_path = CACHE_DIR / f"{cache_key}.json"
    serialized = json.dumps(asdict(document), ensure_ascii=False, indent=2)

    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=CACHE_DIR,
            prefix=f"{cache_key}.",
            suffix=".tmp",
            delete=False,
        ) as temporary_file:
            temporary_file.write(serialized)
            temporary_path = Path(temporary_file.name)

        temporary_path.replace(cache_path)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def _document_from_dict(data: dict) -> Document:
    return Document(
        document_name=data["document_name"],
        document_type=data["document_type"],
        pages=[_page_from_dict(page_data) for page_data in data.get("pages", [])],
    )


def _page_from_dict(data: dict) -> Page:
    return Page(
        page_number=data["page_number"],
        image_path=data["image_path"],
        paragraphs=[Paragraph(**item) for item in data.get("paragraphs", [])],
        tables=[Table(**item) for item in data.get("tables", [])],
        diagrams=[_diagram_from_dict(item) for item in data.get("diagrams", [])],
    )


def _diagram_from_dict(data: dict) -> Diagram:
    return Diagram(
        diagram_id=data["diagram_id"],
        page_number=data["page_number"],
        title=data.get("title", ""),
        diagram_type=data.get("diagram_type", ""),
        nodes=data.get("nodes", []),
        edges=[Edge(**edge) for edge in data.get("edges", [])],
        validation_score=data.get("validation_score"),
        region=_region_from_dict(data.get("region")),
    )


_REGION_OPTIONAL_FIELDS = ("scale", "padding", "strategy")


def _region_from_dict(data: dict | None) -> DiagramRegion | None:
    if not data:
        return None
    return DiagramRegion(
        bbox=tuple(data["bbox"]),
        **{key: data[key] for key in _REGION_OPTIONAL_FIELDS if key in data},
    )


def source_fingerprint() -> str:
    digest = hashlib.sha256()

    source_paths = [
        _PROJECT_ROOT / "config.py",
        _PROJECT_ROOT / "document_processing_pipeline.py",
        _PROJECT_ROOT / "models",
        _PROJECT_ROOT / "services",
        _PROJECT_ROOT / "storage",
        _PROJECT_ROOT / "utils",
        _PROJECT_ROOT / "validators",
        _PROJECT_ROOT / "prompts",
    ]

    for path in source_paths:
        if path.is_file():
            digest.update(path.read_bytes())
            digest.update(str(path).encode("utf-8"))
            continue

        if not path.is_dir():
            continue

        patterns = ("*.txt",) if path.name == "prompts" else ("*.py",)
        for source_file in sorted(
            candidate
            for pattern in patterns
            for candidate in path.rglob(pattern)
            if "__pycache__" not in candidate.parts
        ):
            digest.update(str(source_file).encode("utf-8"))
            digest.update(source_file.read_bytes())

    return digest.hexdigest()
