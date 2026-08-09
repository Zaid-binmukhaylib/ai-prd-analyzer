from models.document_entities import Document, Table
from utils.arabic_text import normalize_arabic

STEP_NUMBER_FIELD = "رقم الخطوة"
STEP_NAME_FIELD = "اسم الخطوة"
MIN_CARD_FIELDS = 4
MIN_CARD_COVERAGE = 0.9


def _table_fields(table: Table) -> dict[str, str]:
    if len(table.headers) != 2:
        return {}

    fields = {str(table.headers[0]).strip(): str(table.headers[1]).strip()}

    for row in table.rows:
        if len(row) == 2:
            fields[str(row[0]).strip()] = str(row[1]).strip()

    return fields


def _step_cards(document: Document) -> tuple[dict[str, dict], int]:
    cards = {}
    candidates = 0

    for page in document.pages:
        for table in page.tables:
            fields = _table_fields(table)
            if not fields:
                continue

            looks_like_card = (
                STEP_NUMBER_FIELD in fields
                or STEP_NAME_FIELD in fields
                or len(fields) >= MIN_CARD_FIELDS
            )
            if looks_like_card:
                candidates += 1

            name = fields.get(STEP_NAME_FIELD, "").strip()
            if not name:
                continue

            cards[normalize_arabic(name)] = {
                "name": name,
                "number": fields.get(STEP_NUMBER_FIELD, "").strip(),
                "page": page.page_number,
                "fields": fields,
            }

    return cards, candidates


def _changed_fields(before: dict, after: dict) -> list[str]:
    names = set(before["fields"]) | set(after["fields"])
    return sorted(
        field
        for field in names
        if field not in (STEP_NUMBER_FIELD,)
        and normalize_arabic(before["fields"].get(field, ""))
        != normalize_arabic(after["fields"].get(field, ""))
    )


def build_step_inventory(document_a: Document, document_b: Document) -> str:
    cards_a, candidates_a = _step_cards(document_a)
    cards_b, candidates_b = _step_cards(document_b)

    if not cards_a and not cards_b:
        return "لم تُستخرج خطوات مرقّمة من المستندين، فلا جرد محسوب."

    complete = (
        len(cards_a) >= candidates_a * MIN_CARD_COVERAGE
        and len(cards_b) >= candidates_b * MIN_CARD_COVERAGE
    )

    added = [cards_b[key] for key in cards_b if key not in cards_a]
    removed = [cards_a[key] for key in cards_a if key not in cards_b]

    shared = [key for key in cards_a if key in cards_b]
    moved = [
        (cards_a[key], cards_b[key])
        for key in shared
        if cards_a[key]["number"] != cards_b[key]["number"]
    ]
    modified = [
        (cards_a[key], cards_b[key], _changed_fields(cards_a[key], cards_b[key]))
        for key in shared
    ]
    modified = [entry for entry in modified if entry[2]]

    lines = [
        f"خطوات قُرئت كاملة: المستند الأول {len(cards_a)} من {candidates_a}، "
        f"المستند الثاني {len(cards_b)} من {candidates_b}.",
        "",
    ]

    if complete:
        lines += [f"مضافة ({len(added)}):"]
        lines += [f"- {card['number']} {card['name']}" for card in added] or ["- لا شيء"]

        lines += ["", f"محذوفة ({len(removed)}):"]
        lines += [f"- {card['number']} {card['name']}" for card in removed] or ["- لا شيء"]
    else:
        lines += [
            "الإضافة والحذف: لا يمكن حسمهما، لأن بعض جداول الخطوات لم تُقرأ كاملة.",
            "لا تعتمد على هذا الجرد في تصنيف خطوة بأنها مضافة أو محذوفة، وحدد ذلك من",
            "محتوى المستندين نفسه، وإن بقي الأمر غير واضح فصنّفه غير واضح.",
        ]

    lines += ["", f"منقولة، أي تغير رقمها مع بقاء اسمها ({len(moved)}):"]
    lines += [
        f"- {before['name']}: {before['number']} إلى {after['number']}"
        for before, after in moved
    ] or ["- لا شيء"]

    lines += ["", f"تغيرت حقولها ({len(modified)}):"]
    lines += [
        f"- {before['name']}: {'، '.join(fields)}"
        for before, after, fields in modified
    ] or ["- لا شيء"]

    return "\n".join(lines)
