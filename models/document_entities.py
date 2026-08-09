from dataclasses import dataclass, field


@dataclass
class Paragraph:
    paragraph_id: str
    page_number: int
    text: str


@dataclass
class Table:
    table_id: str
    page_number: int
    headers: list[str] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)


@dataclass
class Edge:
    source: str
    target: str
    label: str = ""
    uncertain: bool = False


@dataclass
class DiagramRegion:
    bbox: tuple[int, int, int, int]
    scale: float = 2.2
    padding: float = 0.02
    strategy: str = "diagram_region_v1"


@dataclass
class Diagram:
    diagram_id: str
    page_number: int

    title: str = ""
    diagram_type: str = ""

    nodes: list[str] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)

    validation_score: float | None = None
    region: DiagramRegion | None = None


@dataclass
class Page:
    page_number: int
    image_path: str
    paragraphs: list[Paragraph] = field(default_factory=list)
    tables: list[Table] = field(default_factory=list)
    diagrams: list[Diagram] = field(default_factory=list)


@dataclass
class Document:
    document_name: str
    document_type: str
    pages: list[Page] = field(default_factory=list)

    @property
    def total_pages(self) -> int:
        return len(self.pages)
