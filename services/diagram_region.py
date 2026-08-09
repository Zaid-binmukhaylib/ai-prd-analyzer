import hashlib
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image

from config import TEMP_DIR
from models.document_entities import DiagramRegion

STRATEGY = "diagram_region_v1"
EMBEDDED_STRATEGY = "embedded_diagram_v1"

INK_BRIGHTNESS = 205
INK_SAT = 40
CELL = 16
MIN_CELL_INK = 10
MIN_MAIN_CELLS = 40
MERGE_MARGIN = 2
PADDING = 0.02
SCALE = 2.2
EMBEDDED_MAX_WIDTH = 3000

_CROPS_DIR = TEMP_DIR / "diagram_crops"


def detect_region(image_path: str) -> DiagramRegion | None:
    bbox = _detect_bbox(image_path)
    if bbox is None:
        return None
    return DiagramRegion(bbox=bbox, scale=SCALE, padding=PADDING, strategy=STRATEGY)


def prepare_for_vlm(page_image_path: str, region: DiagramRegion | None) -> str:
    if region is None:
        return page_image_path

    source = Path(page_image_path)
    _CROPS_DIR.mkdir(parents=True, exist_ok=True)
    fingerprint = hashlib.sha1(
        f"{region.bbox}|{region.scale}|{region.padding}|{region.strategy}".encode()
    ).hexdigest()[:10]
    output_path = _CROPS_DIR / f"{source.parent.name}__{source.stem}__{fingerprint}.png"

    if output_path.exists():
        return str(output_path)

    image = Image.open(page_image_path).convert("RGB")
    cropped = image.crop(tuple(region.bbox))
    width, height = cropped.size
    cropped = cropped.resize(
        (int(width * region.scale), int(height * region.scale)),
        Image.LANCZOS,
    )
    cropped.save(output_path)
    return str(output_path)


def prepare_embedded_for_vlm(image_path: str) -> str:
    with Image.open(image_path) as image:
        width, height = image.size

    # Upscaling past this width adds payload without adding readable detail.
    scale = max(1.0, min(SCALE, EMBEDDED_MAX_WIDTH / width)) if width else SCALE

    region = DiagramRegion(
        bbox=(0, 0, width, height),
        scale=scale,
        padding=0,
        strategy=EMBEDDED_STRATEGY,
    )
    return prepare_for_vlm(image_path, region)


def _detect_bbox(image_path: str) -> tuple[int, int, int, int] | None:
    image = Image.open(image_path).convert("RGB")
    width, height = image.size
    pixels = np.asarray(image)

    brightness = pixels.mean(axis=2)
    saturation = pixels.max(axis=2) - pixels.min(axis=2)
    ink = (brightness < INK_BRIGHTNESS) | (saturation > INK_SAT)

    active_cells = _grid_activity(ink, height, width)
    clusters = _connected_cells(active_cells)
    if not clusters:
        return None

    clusters.sort(key=len, reverse=True)
    main_cluster = clusters[0]
    if len(main_cluster) < MIN_MAIN_CELLS:
        return None

    main_rows = [row for row, _ in main_cluster]
    main_top, main_bottom = min(main_rows), max(main_rows)

    merged_cells = []
    for cluster in clusters:
        rows = [row for row, _ in cluster]
        if min(rows) <= main_bottom + MERGE_MARGIN and max(rows) >= main_top - MERGE_MARGIN:
            merged_cells.extend(cluster)

    rows = [row for row, _ in merged_cells]
    cols = [col for _, col in merged_cells]
    x0, y0 = min(cols) * CELL, min(rows) * CELL
    x1, y1 = (max(cols) + 1) * CELL, (max(rows) + 1) * CELL

    pad = int(PADDING * max(width, height))
    return (
        max(0, x0 - pad),
        max(0, y0 - pad),
        min(width, x1 + pad),
        min(height, y1 + pad),
    )


def _grid_activity(ink: np.ndarray, height: int, width: int) -> np.ndarray:
    grid_height, grid_width = height // CELL, width // CELL
    trimmed = ink[: grid_height * CELL, : grid_width * CELL]
    blocks = trimmed.reshape(grid_height, CELL, grid_width, CELL).sum(axis=(1, 3))
    return blocks > MIN_CELL_INK


def _connected_cells(active_cells: np.ndarray) -> list[list[tuple[int, int]]]:
    grid_height, grid_width = active_cells.shape
    seen = np.zeros_like(active_cells)
    clusters = []

    for start_row in range(grid_height):
        for start_col in range(grid_width):
            if not active_cells[start_row, start_col] or seen[start_row, start_col]:
                continue

            queue = deque([(start_row, start_col)])
            seen[start_row, start_col] = True
            cluster = []

            while queue:
                row, col = queue.popleft()
                cluster.append((row, col))

                for row_offset in (-1, 0, 1):
                    for col_offset in (-1, 0, 1):
                        next_row, next_col = row + row_offset, col + col_offset
                        if (
                            0 <= next_row < grid_height
                            and 0 <= next_col < grid_width
                            and active_cells[next_row, next_col]
                            and not seen[next_row, next_col]
                        ):
                            seen[next_row, next_col] = True
                            queue.append((next_row, next_col))

            clusters.append(cluster)

    return clusters
