import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from math import ceil
from pathlib import Path

import numpy as np
from PIL import Image

from config import (
    PROMPTS_DIR,
    MAX_WORKERS,
    EMPTY_PAGE_RETRIES,
    DIAGRAM_REFINE_RUNS,
    DIAGRAM_TEMPERATURE,
)
from services.document_page_renderer import render_document
from services.qwen_vl_service import extract_page_information
from services import diagram_region
from validators.workflow_topology_validator import validate_workflow
from storage.unified_document_store import UnifiedDocumentStore
from storage import document_cache
from models.document_entities import Document, Page, Paragraph, Table, Diagram, Edge
from utils.application_logger import get_logger
from utils.arabic_text import normalize_arabic as _norm

logger = get_logger(__name__)

_PAGE_READ_PROMPT_PATH = PROMPTS_DIR / "page_read.txt"
_DIAGRAM_READ_PROMPT_PATH = PROMPTS_DIR / "diagram_read.txt"

_FURNITURE_PAGE_RATIO = 0.6
_FURNITURE_MIN_PAGES = 3
_FURNITURE_MAX_KEY_LENGTH = 140
_MIN_CARD_FIELDS = 3
_VERBATIM_MIN_CORE = 3
_VERBATIM_MIN_NATIVE = 20


@dataclass
class PipelineResult:
    store: UnifiedDocumentStore
    processed_pages: int
    failed_pages: list[int] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def process_document(file_path: str, document_type: str = "BRD") -> PipelineResult:
    logger.info("Processing %s", file_path)

    page_read_prompt = _load_page_prompt()
    diagram_read_prompt = _load_diagram_prompt()

    cache_key = document_cache.compute_cache_key(
        file_path,
        "\n\n--- DIAGRAM EXTRACTION PROMPT ---\n\n".join(
            (page_read_prompt, diagram_read_prompt)
        ),
        document_type,
    )
    try:
        cached_document = document_cache.load(cache_key)
    except (OSError, ValueError, TypeError, KeyError):
        logger.exception("Ignoring invalid cache entry for %s", file_path)
        cached_document = None

    if cached_document is not None:
        logger.info("Cache hit — loaded %s without re-extraction", file_path)
        cached_warnings = _empty_page_warnings(cached_document.pages)
        return PipelineResult(
            store=UnifiedDocumentStore(cached_document),
            processed_pages=cached_document.total_pages,
            failed_pages=[],
            warnings=["loaded from cache", *cached_warnings],
        )

    rendered = render_document(file_path)
    document_page_image_paths = rendered.page_image_paths
    diagram_images_by_page = getattr(rendered, "diagram_images_by_page", {})
    page_texts = getattr(rendered, "page_texts", [])
    logger.info(
        "Rendered %d pages, %d page(s) carry an embedded diagram picture",
        len(document_page_image_paths),
        len(diagram_images_by_page),
    )

    pages_by_number = {}
    failed_page_numbers = set()

    with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
        future_to_page_number = {
            executor.submit(
                _process_page,
                image_path=page_image_path,
                page_number=page_index + 1,
                page_read_prompt=page_read_prompt,
                diagram_read_prompt=diagram_read_prompt,
                embedded_diagram_paths=diagram_images_by_page.get(page_index + 1, []),
                fallback_text=_page_text(page_texts, page_index + 1),
            ): page_index + 1
            for page_index, page_image_path in enumerate(document_page_image_paths)
        }

        for future in as_completed(future_to_page_number):
            page_number = future_to_page_number[future]
            try:
                pages_by_number[page_number] = future.result()
                logger.info("Extracted page %d", page_number)
            except Exception:
                logger.exception("Page %d failed", page_number)
                failed_page_numbers.add(page_number)

    _retry_failed_pages(
        pages_by_number,
        failed_page_numbers,
        document_page_image_paths,
        page_read_prompt,
        diagram_read_prompt,
        diagram_images_by_page,
        page_texts,
    )

    _retry_empty_pages(
        pages_by_number,
        document_page_image_paths,
        page_read_prompt,
        diagram_read_prompt,
        diagram_images_by_page,
        page_texts,
    )

    processed_document_pages = [
        pages_by_number[page_number]
        for page_number in sorted(pages_by_number)
    ]

    _verbatim_correct(processed_document_pages, page_texts)
    _drop_repeated_furniture(processed_document_pages)
    _normalize_field_value_tables(processed_document_pages)
    _repair_shifted_cards(processed_document_pages)
    _merge_split_cards(processed_document_pages)

    pipeline_warnings = _empty_page_warnings(processed_document_pages)

    document = Document(
        document_name=Path(file_path).stem,
        document_type=document_type,
        pages=processed_document_pages,
    )

    if failed_page_numbers or _has_suspicious_empty_pages(processed_document_pages):
        pipeline_warnings.append(
            "Incomplete extraction was not cached; affected pages will be retried next time."
        )
    else:
        document_cache.save(cache_key, document)

    document_store = UnifiedDocumentStore(document)

    logger.info(
        "Done. ok=%d failed=%d warnings=%d",
        len(processed_document_pages),
        len(failed_page_numbers),
        len(pipeline_warnings),
    )

    return PipelineResult(
        store=document_store,
        processed_pages=len(processed_document_pages),
        failed_pages=sorted(failed_page_numbers),
        warnings=pipeline_warnings,
    )


def _process_page(
    image_path: str,
    page_number: int,
    page_read_prompt: str,
    diagram_read_prompt: str,
    embedded_diagram_paths: list[str] | None = None,
    fallback_text: str = "",
) -> Page:
    embedded_diagram_paths = embedded_diagram_paths or []
    page = _extract_page(image_path, page_number, page_read_prompt)
    _apply_native_text_fallback(page, fallback_text)
    recovered_diagrams = _add_missing_embedded_diagrams(
        page,
        embedded_diagram_paths,
        diagram_read_prompt,
    )
    if not recovered_diagrams:
        _refine_page_diagrams(page, embedded_diagram_paths, diagram_read_prompt)
    _validate_diagrams(page)
    return page


def _refine_page_diagrams(
    page: Page,
    embedded_diagram_paths: list[str],
    diagram_read_prompt: str,
) -> None:
    if not page.diagrams:
        return

    if len(embedded_diagram_paths) == len(page.diagrams):
        for diagram, diagram_image_path in zip(page.diagrams, embedded_diagram_paths):
            prepared_path = diagram_region.prepare_embedded_for_vlm(
                diagram_image_path
            )
            variants = _collect_refinement_variants(
                prepared_path, diagram_read_prompt, diagram_count=1
            )[0]
            if variants:
                _apply_voted_diagram(diagram, variants)
        source = "embedded picture"
    else:
        crop_path = _ink_crop(page)
        if crop_path is None:
            return

        variants_per_diagram = _collect_refinement_variants(
            crop_path, diagram_read_prompt, len(page.diagrams)
        )
        for diagram, variants in zip(page.diagrams, variants_per_diagram):
            if variants:
                _apply_voted_diagram(diagram, variants)
        source = "ink-density crop"

    logger.info(
        "Page %d: diagrams re-read from %s (%d runs, majority vote)",
        page.page_number, source, DIAGRAM_REFINE_RUNS,
    )


def _add_missing_embedded_diagrams(
    page: Page,
    embedded_diagram_paths: list[str],
    diagram_read_prompt: str,
) -> bool:
    if page.diagrams or not embedded_diagram_paths:
        return False

    recovered = False

    for diagram_image_path in embedded_diagram_paths:
        prepared_path = diagram_region.prepare_embedded_for_vlm(
            diagram_image_path
        )
        variants = _collect_refinement_variants(
            prepared_path, diagram_read_prompt, diagram_count=1
        )[0]
        if not variants:
            continue

        diagram = Diagram(
            diagram_id=f"page_{page.page_number}_diagram_{len(page.diagrams) + 1}",
            page_number=page.page_number,
        )
        _apply_voted_diagram(diagram, variants)
        if diagram.nodes or diagram.edges or diagram.title:
            page.diagrams.append(diagram)
            recovered = True

    if page.diagrams:
        logger.info(
            "Page %d: recovered %d embedded diagram(s) after empty initial read",
            page.page_number,
            len(page.diagrams),
        )

    return recovered


def _apply_native_text_fallback(page: Page, fallback_text: str) -> None:
    if page.paragraphs or page.tables or page.diagrams:
        return

    paragraphs = _native_paragraphs(fallback_text)
    if not paragraphs:
        return

    page.paragraphs = [
        Paragraph(
            paragraph_id=f"page_{page.page_number}_paragraph_{index}",
            page_number=page.page_number,
            text=paragraph,
        )
        for index, paragraph in enumerate(paragraphs, start=1)
    ]
    logger.info(
        "Page %d: recovered %d paragraph(s) from native PDF text",
        page.page_number,
        len(page.paragraphs),
    )


def _native_paragraphs(text: str) -> list[str]:
    paragraphs = []
    for line in text.replace("\r\n", "\n").splitlines():
        paragraph = line.strip()
        if not paragraph:
            continue
        paragraphs.append(paragraph)

    return paragraphs


def _split_affixes(token: str) -> tuple[str, str, str]:
    match = re.match(r"^(\W*)(.*?)(\W*)$", token, re.DOTALL)
    return match.group(1), match.group(2), match.group(3)


def _fingerprint(core: str) -> str:
    return "".join(sorted(_norm(core)))


def _core_tokens(text: str) -> list[str]:
    return [_split_affixes(token)[1] for token in text.split()]


def _correctable_slots(page: Page):
    for paragraph in page.paragraphs:
        yield paragraph.text, lambda value, p=paragraph: setattr(p, "text", value)

    for table in page.tables:
        for index, header in enumerate(table.headers):
            yield str(header), lambda value, t=table, i=index: t.headers.__setitem__(i, value)
        for row in table.rows:
            for index, cell in enumerate(row):
                yield str(cell), lambda value, r=row, i=index: r.__setitem__(i, value)


def _corrected_text(
    text: str,
    native_cores: list[str],
    page_prints: set[str],
    spelling: dict[str, Counter],
) -> str:
    spans = [match.span() for match in re.finditer(r"\S+", text)]
    if not spans:
        return text

    parts = [_split_affixes(text[start:end]) for start, end in spans]
    cores = [part[1] for part in parts]

    suspects = {
        index
        for index, core in enumerate(cores)
        if len(core) >= _VERBATIM_MIN_CORE and _fingerprint(core) not in page_prints
    }
    if not suspects:
        return text

    replacements = {}

    for tag, i1, i2, j1, j2 in SequenceMatcher(
        None, native_cores, cores, autojunk=False
    ).get_opcodes():
        if tag != "replace" or (i2 - i1) != (j2 - j1):
            continue

        for offset in range(j2 - j1):
            index = j1 + offset
            if index not in suspects:
                continue

            native_core = native_cores[i1 + offset]
            if len(native_core) < _VERBATIM_MIN_CORE:
                continue

            # The PDF text layer reorders some Arabic letters, so it can prove
            # which letters a word has but not how it is written. Only correct
            # when the reader itself produced that spelling somewhere else.
            known = spelling.get(_fingerprint(native_core))
            if not known:
                continue

            replacements[index] = known.most_common(1)[0][0]

    if not replacements:
        return text

    rebuilt = []
    cursor = 0

    for index, (start, end) in enumerate(spans):
        if index not in replacements:
            continue
        prefix, _, suffix = parts[index]
        rebuilt.append(text[cursor:start])
        rebuilt.append(prefix + replacements[index] + suffix)
        cursor = end

    rebuilt.append(text[cursor:])
    return "".join(rebuilt)


def _document_spelling(pages: list[Page]) -> dict[str, Counter]:
    spelling = defaultdict(Counter)

    for page in pages:
        for text, _ in _correctable_slots(page):
            for core in _core_tokens(text):
                if len(core) >= _VERBATIM_MIN_CORE:
                    spelling[_fingerprint(core)][core] += 1

    return spelling


def _verbatim_correct(pages: list[Page], page_texts: list[str]) -> None:
    if not page_texts:
        return

    spelling = _document_spelling(pages)
    corrected_count = 0

    for page in pages:
        native_text = _page_text(page_texts, page.page_number)
        native_cores = [core for core in _core_tokens(native_text) if core]
        if len(native_cores) < _VERBATIM_MIN_NATIVE:
            continue

        page_prints = {
            _fingerprint(core)
            for core in native_cores
            if len(core) >= _VERBATIM_MIN_CORE
        }

        for text, write in list(_correctable_slots(page)):
            corrected = _corrected_text(text, native_cores, page_prints, spelling)
            if corrected != text:
                write(corrected)
                corrected_count += 1

    if corrected_count:
        logger.info(
            "Corrected %d text(s) against the native document text",
            corrected_count,
        )


def _field_labels_in_document(tables: list[Table]) -> Counter:
    labels = Counter()

    for table in tables:
        if len(table.headers) != 2 or len(table.rows) < 2:
            continue
        for row in table.rows:
            if len(row) == 2 and str(row[0]).strip():
                labels[_norm(str(row[0]))] += 1

    return labels


def _normalize_field_value_tables(pages: list[Page]) -> None:
    tables = [table for page in pages for table in page.tables]
    if not tables:
        return

    field_labels = _field_labels_in_document(tables)
    header_signatures = Counter(
        tuple(_norm(str(header)) for header in table.headers) for table in tables
    )

    flipped_count = 0

    for table in tables:
        if len(table.rows) != 1 or len(table.headers) < _MIN_CARD_FIELDS:
            continue

        values = [str(value) for value in table.rows[0]]
        if len(values) != len(table.headers):
            continue

        signature = tuple(_norm(str(header)) for header in table.headers)

        # Either signal is enough on its own. Requiring the learned field
        # labels first would fail exactly when most cards are transposed and
        # there is almost nothing upright left to learn from.
        known = sum(1 for label in signature if label in field_labels)
        looks_like_field_list = bool(field_labels) and known >= len(signature) - 1
        repeats_as_card = header_signatures[signature] >= 2

        if not (looks_like_field_list or repeats_as_card):
            continue

        table.rows = [
            [str(header), value]
            for header, value in zip(table.headers[1:], values[1:])
        ]
        table.headers = [str(table.headers[0]), values[0]]
        flipped_count += 1

    if flipped_count:
        logger.info("Restored %d transposed field/value table(s)", flipped_count)


def _card_fields(table: Table) -> list[str]:
    if len(table.headers) != 2:
        return []

    fields = [_norm(str(table.headers[0]))]
    fields += [_norm(str(row[0])) for row in table.rows if len(row) == 2]
    return fields


def _canonical_card_fields(tables: list[Table]) -> list[str]:
    sequences = Counter()

    for table in tables:
        fields = _card_fields(table)
        if len(fields) >= _MIN_CARD_FIELDS:
            sequences[tuple(fields)] += 1

    if not sequences:
        return []

    # Frequency first: the real field list repeats on every card, while a
    # mangled table appears once and can easily be the longest.
    return list(max(sequences, key=lambda fields: (sequences[fields], len(fields))))


def _canonical_card_labels(tables: list[Table], canonical: list[str]) -> list[str]:
    for table in tables:
        if _card_fields(table) != canonical:
            continue
        return [str(table.headers[0])] + [str(row[0]) for row in table.rows]

    return []


def _repair_shifted_cards(pages: list[Page]) -> None:
    tables = [table for page in pages for table in page.tables]
    canonical = _canonical_card_fields(tables)
    labels = _canonical_card_labels(tables, canonical)

    if len(labels) < _MIN_CARD_FIELDS:
        return

    repaired_count = 0

    for table in tables:
        if len(table.headers) != 2 or len(table.rows) < 2:
            continue

        signature = [_norm(str(header)) for header in table.headers]
        if signature != canonical[:2]:
            continue

        head_row = [str(cell) for cell in table.rows[0]]
        if len(head_row) != 2 or not head_row[0].strip() or not head_row[1].strip():
            continue

        tail_rows = table.rows[1:]
        if any(len(row) != 2 or str(row[0]).strip() for row in tail_rows):
            continue

        values = head_row + [str(row[1]) for row in tail_rows]
        if len(values) != len(labels):
            continue

        table.headers = [labels[0], values[0]]
        table.rows = [
            [label, value] for label, value in zip(labels[1:], values[1:])
        ]
        repaired_count += 1

    if repaired_count:
        logger.info(
            "Restored %d field/value table(s) whose field names were dropped",
            repaired_count,
        )


def _merge_split_cards(pages: list[Page]) -> None:
    ordered = [
        (page, table)
        for page in sorted(pages, key=lambda page: page.page_number)
        for table in page.tables
    ]
    canonical = _canonical_card_fields([table for _, table in ordered])

    if len(canonical) < _MIN_CARD_FIELDS:
        return

    merged_count = 0
    index = 0

    while index < len(ordered) - 1:
        _, head_table = ordered[index]
        tail_page, tail_table = ordered[index + 1]

        head_fields = _card_fields(head_table)
        tail_fields = _card_fields(tail_table)

        if head_fields and tail_fields and head_fields + tail_fields == canonical:
            head_table.rows = head_table.rows + [list(tail_table.headers)] + tail_table.rows
            tail_page.tables.remove(tail_table)
            ordered.pop(index + 1)
            merged_count += 1
            continue

        index += 1

    if merged_count:
        logger.info("Merged %d table(s) split across page boundaries", merged_count)


def _furniture_key(text: str) -> str:
    return re.sub(r"[\d\s\W_]+", " ", _norm(text)).strip()


def _drop_repeated_furniture(pages: list[Page]) -> None:
    if len(pages) < _FURNITURE_MIN_PAGES:
        return

    page_numbers_by_key = defaultdict(set)

    for page in pages:
        for paragraph in page.paragraphs:
            key = _furniture_key(paragraph.text)
            if key and len(key) <= _FURNITURE_MAX_KEY_LENGTH:
                page_numbers_by_key[key].add(page.page_number)

    threshold = max(2, ceil(_FURNITURE_PAGE_RATIO * len(pages)))
    furniture_keys = {
        key
        for key, page_numbers in page_numbers_by_key.items()
        if len(page_numbers) >= threshold
    }

    if not furniture_keys:
        return

    removed_count = 0

    for page in pages:
        # The cover repeats the logo and the classification stamp on purpose,
        # so it is the one page where that text is content.
        if page.page_number == 1:
            continue

        kept_paragraphs = [
            paragraph
            for paragraph in page.paragraphs
            if _furniture_key(paragraph.text) not in furniture_keys
        ]

        # Page furniture never makes up a whole page. If it looks like it does,
        # the repeated text is real content and dropping it would lose the page.
        if not kept_paragraphs and not page.tables and not page.diagrams:
            continue

        removed_count += len(page.paragraphs) - len(kept_paragraphs)
        page.paragraphs = kept_paragraphs

    logger.info(
        "Removed %d repeated furniture paragraph(s) matching %d pattern(s)",
        removed_count,
        len(furniture_keys),
    )


def _ink_crop(page: Page) -> str | None:
    try:
        region = diagram_region.detect_region(page.image_path)
    except Exception:
        logger.exception(
            "Page %d: could not inspect the page image for a diagram region",
            page.page_number,
        )
        return None

    # Only record a region that was actually found. Writing None back would
    # erase the region a previous pass had already established.
    if region is None:
        return None

    for diagram in page.diagrams:
        diagram.region = region

    crop_path = diagram_region.prepare_for_vlm(page.image_path, region)
    return crop_path if crop_path != page.image_path else None


def _collect_refinement_variants(
    crop_path: str,
    page_read_prompt: str,
    diagram_count: int,
) -> list[list[dict]]:
    variants_per_diagram = [[] for _ in range(diagram_count)]

    with ThreadPoolExecutor(max_workers=DIAGRAM_REFINE_RUNS) as executor:
        futures = [
            executor.submit(
                extract_page_information,
                crop_path,
                page_read_prompt,
                DIAGRAM_TEMPERATURE,
            )
            for _ in range(DIAGRAM_REFINE_RUNS)
        ]

        for future in futures:
            try:
                content = future.result()
            except Exception:
                logger.exception("Diagram refinement run failed, skipping")
                continue

            diagrams = content.get("diagrams", [])
            if not isinstance(diagrams, list):
                continue

            for index in range(diagram_count):
                if index < len(diagrams) and isinstance(diagrams[index], dict):
                    variants_per_diagram[index].append(diagrams[index])

    return variants_per_diagram


def _apply_voted_diagram(
    diagram: Diagram,
    variants: list[dict],
) -> None:
    valid_variants = [
        variant
        for variant in variants
        if isinstance(variant, dict)
    ]

    if not valid_variants:
        return

    majority = len(valid_variants) // 2 + 1

    node_votes = {}
    node_order = []
    node_text_by_key = {}
    text_votes = defaultdict(Counter)

    for variant in valid_variants:
        nodes = variant.get("nodes", [])
        if not isinstance(nodes, list):
            continue

        counted_nodes = set()

        for node in nodes:
            if not isinstance(node, str):
                continue

            raw_key = _norm(node)
            key = _match_node_key(raw_key, node_text_by_key)
            if not key or key in counted_nodes:
                continue

            counted_nodes.add(key)

            text_votes[key][node] += 1
            node_text_by_key[key] = text_votes[key].most_common(1)[0][0]

            if key not in node_order:
                node_order.append(key)

            node_votes[key] = node_votes.get(key, 0) + 1

    voted_node_keys = {
        key
        for key, count in node_votes.items()
        if count >= majority
    }

    edge_votes = {}

    for variant in valid_variants:
        raw_edges = variant.get("edges", [])
        if not isinstance(raw_edges, list):
            continue

        counted_edges = set()

        for raw_edge in raw_edges:
            if not isinstance(raw_edge, (list, tuple)) or len(raw_edge) < 2:
                continue

            source = raw_edge[0]
            target = raw_edge[1]
            label = raw_edge[2] if len(raw_edge) > 2 else ""

            if not isinstance(source, str) or not isinstance(target, str):
                continue

            if not isinstance(label, str):
                label = str(label)

            source_key = _match_node_key(_norm(source), node_text_by_key)
            target_key = _match_node_key(_norm(target), node_text_by_key)
            label_key = _norm(label)

            if not source_key or not target_key:
                continue

            edge_key = (source_key, target_key, label_key)

            if edge_key in counted_edges:
                continue

            counted_edges.add(edge_key)

            slot = edge_votes.setdefault(
                edge_key,
                {
                    "count": 0,
                    "source": source,
                    "target": target,
                    "label": label,
                },
            )
            slot["count"] += 1

            node_text_by_key.setdefault(source_key, source)
            node_text_by_key.setdefault(target_key, target)

            if source_key not in node_order:
                node_order.append(source_key)
            if target_key not in node_order:
                node_order.append(target_key)

    voted_edges = []

    # An edge needs corroboration, but never more than the vote can supply:
    # with a single refinement run every edge would otherwise be discarded.
    min_edge_votes = min(2, len(valid_variants))

    for edge_key, slot in edge_votes.items():
        source_key, target_key, _ = edge_key
        vote_count = slot["count"]

        if vote_count < min_edge_votes:
            continue

        if (
            source_key not in voted_node_keys
            or target_key not in voted_node_keys
        ):
            continue

        voted_edges.append(
            Edge(
                source=node_text_by_key[source_key],
                target=node_text_by_key[target_key],
                label=slot["label"],
                uncertain=vote_count < majority,
            )
        )

    voted_nodes = [
        node_text_by_key[key]
        for key in node_order
        if key in voted_node_keys
    ]

    # A completely empty vote usually means OCR failed on a small diagram.
    # Preserve the initial extraction instead of replacing useful data with blanks.
    if voted_nodes:
        diagram.nodes = voted_nodes
        diagram.edges = voted_edges

    title_votes = {}

    for variant in valid_variants:
        title = variant.get("title")
        if not isinstance(title, str) or not title.strip():
            continue

        title_key = _norm(title)
        slot = title_votes.setdefault(
            title_key,
            {
                "count": 0,
                "text": title,
            },
        )
        slot["count"] += 1

    if title_votes:
        diagram.title = max(
            title_votes.values(),
            key=lambda slot: slot["count"],
        )["text"]


def _match_node_key(
    raw_key: str,
    node_text_by_key: dict[str, str],
) -> str:
    if not raw_key or raw_key in node_text_by_key:
        return raw_key

    best_key = ""
    best_ratio = 0.0

    for known_key in node_text_by_key:
        if min(len(raw_key), len(known_key)) < 5:
            continue

        ratio = SequenceMatcher(None, raw_key, known_key).ratio()
        if ratio > best_ratio:
            best_key = known_key
            best_ratio = ratio

    return best_key if best_ratio >= 0.88 else raw_key


def _retry_empty_pages(
    pages_by_number: dict[int, Page],
    document_page_image_paths: list[str],
    page_read_prompt: str,
    diagram_read_prompt: str,
    diagram_images_by_page: dict[int, list[str]],
    page_texts: list[str],
) -> None:
    for page_number in sorted(pages_by_number):
        page = pages_by_number[page_number]

        if not _is_empty_page(page) or not _page_looks_contentful(page.image_path):
            continue

        retried_page = _retry_page(
            page_number,
            document_page_image_paths,
            page_read_prompt,
            diagram_read_prompt,
            diagram_images_by_page,
            page_texts,
            require_content=True,
        )
        if retried_page is not None:
            pages_by_number[page_number] = retried_page


def _retry_failed_pages(
    pages_by_number: dict[int, Page],
    failed_page_numbers: set[int],
    document_page_image_paths: list[str],
    page_read_prompt: str,
    diagram_read_prompt: str,
    diagram_images_by_page: dict[int, list[str]],
    page_texts: list[str],
) -> None:
    for page_number in sorted(failed_page_numbers):
        page = _retry_page(
            page_number,
            document_page_image_paths,
            page_read_prompt,
            diagram_read_prompt,
            diagram_images_by_page,
            page_texts,
            require_content=False,
        )
        if page is not None:
            pages_by_number[page_number] = page
            failed_page_numbers.discard(page_number)


def _retry_page(
    page_number: int,
    page_image_paths: list[str],
    page_read_prompt: str,
    diagram_read_prompt: str,
    diagram_images_by_page: dict[int, list[str]],
    page_texts: list[str],
    require_content: bool,
) -> Page | None:
    last_page = None
    reason = "empty" if require_content else "failed"

    for _ in range(EMPTY_PAGE_RETRIES):
        logger.warning(
            "Page %d %s after parallel pass — retrying sequentially",
            page_number,
            reason,
        )
        try:
            last_page = _process_page(
                page_image_paths[page_number - 1],
                page_number,
                page_read_prompt,
                diagram_read_prompt=diagram_read_prompt,
                embedded_diagram_paths=diagram_images_by_page.get(page_number, []),
                fallback_text=_page_text(page_texts, page_number),
            )
        except Exception:
            logger.exception("Sequential retry for page %d failed", page_number)
            continue

        if not require_content or not _is_empty_page(last_page):
            return last_page

    return last_page


def _page_text(page_texts: list[str], page_number: int) -> str:
    return page_texts[page_number - 1] if page_number <= len(page_texts) else ""


def _empty_page_warnings(pages: list[Page]) -> list[str]:
    return [
        f"Page {page.page_number}: no content extracted"
        for page in pages
        if _is_empty_page(page)
    ]


def _extract_page(
    image_path: str,
    page_number: int,
    page_read_prompt: str,
) -> Page:
    extracted_page_content = extract_page_information(
        image_path,
        page_read_prompt,
    )
    return _build_page(extracted_page_content, page_number, image_path)


def _is_empty_page(page: Page) -> bool:
    return not page.paragraphs and not page.tables and not page.diagrams


def _has_suspicious_empty_pages(pages: list[Page]) -> bool:
    return any(_is_empty_page(page) and _page_looks_contentful(page.image_path) for page in pages)


def _page_looks_contentful(image_path: str) -> bool:
    try:
        with Image.open(image_path) as image:
            grayscale = image.convert("L")
            width, height = grayscale.size

            body = grayscale.crop(
                (
                    int(width * 0.10),
                    int(height * 0.12),
                    int(width * 0.90),
                    int(height * 0.78),
                )
            )
            pixels = np.asarray(body, dtype=np.uint8)
            if pixels.size == 0:
                return False

            mean = float(pixels.mean())
            variance = float(pixels.var())
            dark_ratio = float(np.count_nonzero(pixels < 245)) / pixels.size
            return mean < 253 and variance > 8 and dark_ratio > 0.002
    except Exception:
        logger.exception("Could not inspect page image for content: %s", image_path)
        return True


def _build_page(
    extracted_page_content: dict,
    page_number: int,
    image_path: str,
) -> Page:
    if not isinstance(extracted_page_content, dict):
        raise ValueError("Page extraction must be a JSON object")

    return Page(
        page_number=page_number,
        image_path=image_path,
        paragraphs=_build_paragraphs(extracted_page_content, page_number),
        tables=_build_tables(extracted_page_content, page_number),
        diagrams=_build_diagrams(extracted_page_content, page_number),
    )


def _extracted_list(extracted_page_content: dict, key: str) -> list:
    items = extracted_page_content.get(key, [])
    if not isinstance(items, list):
        raise ValueError(f"'{key}' must be a list")
    return items


def _build_paragraphs(extracted_page_content: dict, page_number: int) -> list[Paragraph]:
    paragraphs = []
    for paragraph_data in _mapping_items(
        extracted_page_content, "paragraphs", page_number
    ):
        text = paragraph_data.get("text")
        if not isinstance(text, str) or not text.strip():
            logger.warning("Page %d: skipped paragraph with invalid text", page_number)
            continue
        paragraphs.append(
            Paragraph(
                paragraph_id=f"page_{page_number}_paragraph_{len(paragraphs) + 1}",
                page_number=page_number,
                text=text,
            )
        )
    return paragraphs


def _build_tables(extracted_page_content: dict, page_number: int) -> list[Table]:
    tables = []
    for table_data in _mapping_items(extracted_page_content, "tables", page_number):
        headers = _string_cells(table_data.get("headers", []))
        raw_rows = table_data.get("rows", [])
        if not isinstance(raw_rows, list):
            logger.warning("Page %d: skipped table with invalid rows", page_number)
            continue
        rows = [
            _string_cells(row)
            for row in raw_rows
            if isinstance(row, (list, tuple))
        ]
        tables.append(
            Table(
                table_id=f"page_{page_number}_table_{len(tables) + 1}",
                page_number=page_number,
                headers=headers,
                rows=rows,
            )
        )
    return tables


def _build_diagrams(extracted_page_content: dict, page_number: int) -> list[Diagram]:
    diagrams = []
    allowed_types = {"Flowchart", "Swimlane", "BPMN", "UML", ""}

    for diagram_data in _mapping_items(
        extracted_page_content, "diagrams", page_number
    ):
        nodes = [
            node
            for node in diagram_data.get("nodes", [])
            if isinstance(node, str) and node.strip()
        ] if isinstance(diagram_data.get("nodes", []), list) else []
        node_text_by_key = {_norm(node): node for node in nodes}

        edges = []
        raw_edges = diagram_data.get("edges", [])
        if isinstance(raw_edges, list):
            for raw_edge in raw_edges:
                if not isinstance(raw_edge, (list, tuple)) or len(raw_edge) < 2:
                    continue
                source, target = raw_edge[0], raw_edge[1]
                if not isinstance(source, str) or not isinstance(target, str):
                    continue
                source_key, target_key = _norm(source), _norm(target)
                if source_key not in node_text_by_key or target_key not in node_text_by_key:
                    logger.warning(
                        "Page %d: skipped diagram edge with undeclared endpoint",
                        page_number,
                    )
                    continue
                label = raw_edge[2] if len(raw_edge) > 2 else ""
                edges.append(
                    Edge(
                        source=node_text_by_key[source_key],
                        target=node_text_by_key[target_key],
                        label=label if isinstance(label, str) else str(label),
                    )
                )

        title = diagram_data.get("title", "")
        diagram_type = diagram_data.get("diagram_type", "")
        diagrams.append(
            Diagram(
                diagram_id=f"page_{page_number}_diagram_{len(diagrams) + 1}",
                page_number=page_number,
                title=title if isinstance(title, str) else "",
                diagram_type=diagram_type if diagram_type in allowed_types else "",
                nodes=nodes,
                edges=edges,
            )
        )
    return diagrams


def _mapping_items(
    extracted_page_content: dict,
    key: str,
    page_number: int,
) -> list[dict]:
    items = []
    for item in _extracted_list(extracted_page_content, key):
        if isinstance(item, dict):
            items.append(item)
        else:
            logger.warning("Page %d: skipped non-object item in '%s'", page_number, key)
    return items


def _string_cells(values) -> list[str]:
    if not isinstance(values, (list, tuple)):
        return []
    return ["" if value is None else str(value) for value in values]


def _validate_diagrams(page: Page) -> None:
    for diagram in page.diagrams:
        workflow_validation_report = validate_workflow(diagram)
        diagram.validation_score = workflow_validation_report.get(
            "validation_score"
        )


def _load_page_prompt() -> str:
    return _PAGE_READ_PROMPT_PATH.read_text(encoding="utf-8")


def _load_diagram_prompt() -> str:
    return _DIAGRAM_READ_PROMPT_PATH.read_text(encoding="utf-8")
