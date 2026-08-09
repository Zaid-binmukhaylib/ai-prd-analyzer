from pathlib import Path

from config import MAX_CHAT_HISTORY_MESSAGES, PROMPTS_DIR
from services import qwen_vl_service
from services.document_diff import build_step_inventory
from storage.unified_document_store import UnifiedDocumentStore


_SUMMARY_PROMPT_PATH = PROMPTS_DIR / "summary.txt"
_CHAT_PROMPT_PATH = PROMPTS_DIR / "chat.txt"
_COMPARE_PROMPT_PATH = PROMPTS_DIR / "compare.txt"


def _ask(prompt: str) -> str:
    return qwen_vl_service.chat_with_document(
        [{"role": "user", "content": prompt}]
    )


def summarize(store: UnifiedDocumentStore) -> str:
    prompt = _load(_SUMMARY_PROMPT_PATH).replace(
        "{context}", store.build_context()
    )
    return _ask(prompt)


def chat(
    store: UnifiedDocumentStore,
    question: str,
    history: list | None = None,
) -> str:
    system_prompt = _load(_CHAT_PROMPT_PATH).replace(
        "{context}", store.build_context()
    )
    conversation_messages = [{"role": "system", "content": system_prompt}]

    if history:
        conversation_messages.extend(history[-MAX_CHAT_HISTORY_MESSAGES:])

    conversation_messages.append({"role": "user", "content": question})
    return qwen_vl_service.chat_with_document(conversation_messages)


def compare(
    store_a: UnifiedDocumentStore,
    store_b: UnifiedDocumentStore,
) -> str:
    prompt = (
        _load(_COMPARE_PROMPT_PATH)
        .replace("{document_a}", store_a.build_context())
        .replace("{document_b}", store_b.build_context())
        .replace(
            "{step_inventory}",
            build_step_inventory(store_a.document, store_b.document),
        )
    )
    return _ask(prompt)


def _load(prompt_path: Path) -> str:
    return prompt_path.read_text(encoding="utf-8")
