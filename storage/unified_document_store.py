from models.document_entities import (
    Diagram,
    Document,
    Page,
    Table,
)


UNCERTAIN_MARKER = "[غير مؤكد]"


def format_diagram(
    diagram: Diagram,
    diagram_mode: str = "text",
) -> str:
    lines = []

    if diagram.title:
        lines.append(f"عنوان المخطط: {diagram.title}")

    lines.extend((f"الصفحة: {diagram.page_number}", ""))

    if diagram_mode != "nodes_only":
        lines.extend(
            (
                "=== Connections ===",
                "",
            )
        )

        if not diagram.edges:
            lines.append("(لا توجد علاقات مستخرجة)")
        else:
            for index, edge in enumerate(diagram.edges, start=1):
                source = str(edge.source).strip()
                target = str(edge.target).strip()
                label = str(edge.label).strip() if edge.label else ""
                uncertainty = f" {UNCERTAIN_MARKER}" if edge.uncertain else ""
                lines.append(
                    f"{index}. Source: {source} | Label: {label} | "
                    f"Target: {target}{uncertainty}"
                )

        lines.append("")

    lines.extend(
        (
            "=== Nodes ===",
            "",
        )
    )

    if not diagram.nodes:
        lines.append("(لا توجد عقد مستخرجة)")
    else:
        lines.extend(f"- {node}" for node in diagram.nodes)

    return "\n".join(lines)


class UnifiedDocumentStore:
    def __init__(self, document: Document):
        self.document = document

    def build_context(
        self,
        pages: list[int] | None = None,
        include_tables: bool = True,
        include_diagrams: bool = True,
        diagram_mode: str = "text",
    ) -> str:
        selected_pages = (
            self.document.pages
            if pages is None
            else [page for page in self.document.pages if page.page_number in pages]
        )
        return "\n\n".join(
            self._format_page(
                page,
                include_tables=include_tables,
                include_diagrams=include_diagrams,
                diagram_mode=diagram_mode,
            )
            for page in selected_pages
        )

    def _format_page(
        self,
        page: Page,
        include_tables: bool = True,
        include_diagrams: bool = True,
        diagram_mode: str = "text",
    ) -> str:
        page_parts = [
            f"--- Page {page.page_number} ---",
            "",
            "=== Text ===",
        ]

        if page.paragraphs:
            page_parts.extend(paragraph.text for paragraph in page.paragraphs)
        else:
            page_parts.append("(No text)")

        if include_tables and page.tables:
            page_parts.extend(("", "=== Tables ==="))

            for index, table in enumerate(page.tables, start=1):
                page_parts.append(f"Table {index}")
                page_parts.append(self._format_table(table))
                page_parts.append("")

        if include_diagrams and page.diagrams:
            page_parts.extend(("", "=== Workflows ==="))

            for index, diagram in enumerate(page.diagrams, start=1):
                page_parts.append(f"Workflow {index}")
                page_parts.append(
                    format_diagram(diagram, diagram_mode=diagram_mode)
                )
                page_parts.append("")

        return "\n".join(page_parts).strip()

    @staticmethod
    def _format_table(table: Table) -> str:
        lines = []

        if table.headers:
            lines.append("| " + " | ".join(map(str, table.headers)) + " |")
            lines.append("|" + "|".join(["---"] * len(table.headers)) + "|")

        for row in table.rows:
            lines.append(
                "| "
                + " | ".join("" if value is None else str(value) for value in row)
                + " |"
            )

        return "\n".join(lines)
