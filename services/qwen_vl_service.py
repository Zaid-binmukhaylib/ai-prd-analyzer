import base64
import json
import mimetypes
import time
from pathlib import Path
from threading import BoundedSemaphore

from openai import OpenAI, APIConnectionError, APIError, APIStatusError

from config import (
    API_KEY,
    MODEL_NAME,
    MAX_RETRIES,
    JSON_RETRIES,
    OPENROUTER_BASE_URL,
    TEMPERATURE,
    PREFERRED_PROVIDERS,
    API_MAX_CONCURRENCY,
    REQUEST_TIMEOUT_SECONDS,
)
from utils.json_response_parser import parse_json

client = OpenAI(
    base_url=OPENROUTER_BASE_URL,
    api_key=API_KEY,
    timeout=REQUEST_TIMEOUT_SECONDS,
)

_RETRYABLE_STATUS = {429, 500, 502, 503, 504}
_REQUEST_LIMIT = BoundedSemaphore(API_MAX_CONCURRENCY)


def _encode_image(image_path: str) -> str:
    path = Path(image_path)
    encoded_image = base64.b64encode(path.read_bytes()).decode("utf-8")
    media_type = mimetypes.guess_type(path.name)[0] or "image/png"
    return f"data:{media_type};base64,{encoded_image}"


def _build_image_messages(image_path: str, prompt: str) -> list:
    image_data_uri = _encode_image(image_path)

    return [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": image_data_uri}},
            ],
        }
    ]


def _send_request(conversation_messages: list, temperature: float):
    with _REQUEST_LIMIT:
        return client.chat.completions.create(
            model=MODEL_NAME,
            messages=conversation_messages,
            temperature=temperature,
            stream=False,
            extra_body={"provider": {"order": PREFERRED_PROVIDERS}},
        )


def _retry_request(conversation_messages: list, temperature: float = TEMPERATURE):
    last_exception = None

    for attempt in range(MAX_RETRIES):
        try:
            response = _send_request(conversation_messages, temperature)
            return _read_response(response)

        except APIStatusError as error:
            if error.status_code not in _RETRYABLE_STATUS:
                raise
            last_exception = error
            time.sleep(2 * (attempt + 1))

        # A truncated or non-JSON body is as transient as a dropped
        # connection, so it gets the same backoff instead of failing the page.
        except (APIConnectionError, APIError, json.JSONDecodeError) as error:
            last_exception = error
            time.sleep(2 * (attempt + 1))

    raise RuntimeError(
        f"Qwen request failed after {MAX_RETRIES} retries: {last_exception}"
    )


def _read_response(response) -> str:
    if not response.choices:
        return ""
    return (response.choices[0].message.content or "").strip()


_JSON_REPAIR_INSTRUCTION = (
    "ردّك السابق لم يكن JSON صالحاً. أعد إرسال المحتوى نفسه ككائن JSON واحد "
    "صالح فقط، بلا أي شرح أو نص قبله أو بعده وبلا علامات ```."
)
_JSON_RETRY_TEMPERATURE = 0.2
_ECHOED_REPLY_LIMIT = 2000


def _extract_json_from_messages(
    conversation_messages: list,
    temperature: float,
) -> dict | list:
    last_exception = None
    messages = conversation_messages

    for attempt in range(JSON_RETRIES):
        # Re-sending the identical request at temperature 0 reproduces the same
        # unparseable reply, so a retry only pays off if something changes:
        # show the model its broken reply and let sampling move off that answer.
        attempt_temperature = (
            temperature if attempt == 0
            else max(temperature, _JSON_RETRY_TEMPERATURE)
        )
        response_text = _retry_request(messages, attempt_temperature)

        try:
            return parse_json(response_text)

        except ValueError as error:
            last_exception = error
            messages = conversation_messages + [
                {
                    "role": "assistant",
                    "content": response_text[:_ECHOED_REPLY_LIMIT],
                },
                {"role": "user", "content": _JSON_REPAIR_INSTRUCTION},
            ]

    raise RuntimeError(
        f"Qwen returned invalid JSON after "
        f"{JSON_RETRIES} retries: {last_exception}"
    )


def _first_str(mapping: dict, keys: tuple) -> str:
    for key in keys:
        value = mapping.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _edge_triplet(edge):
    if isinstance(edge, (list, tuple)):
        return list(edge) if len(edge) >= 2 else None
    if isinstance(edge, dict):
        source = _first_str(edge, ("from", "source", "start", "src"))
        target = _first_str(edge, ("to", "target", "end", "dst", "dest"))
        label = _first_str(edge, ("label", "text", "condition"))
        if source and target:
            return [source, target, label]
    return None


def _normalize_diagram(diagram: dict) -> None:
    id_to_label = {}
    node_labels = []

    raw_nodes = diagram.get("nodes")
    if isinstance(raw_nodes, list):
        for node in raw_nodes:
            if isinstance(node, str):
                text = node.strip()
                if not text:
                    continue
                node_labels.append(text)
                id_to_label.setdefault(text, text)
            elif isinstance(node, dict):
                label = _first_str(node, ("label", "text", "name", "title", "id"))
                if not label:
                    continue
                node_labels.append(label)
                node_id = _first_str(node, ("id", "label", "text", "name"))
                if node_id:
                    id_to_label[node_id] = label
                id_to_label.setdefault(label, label)
        diagram["nodes"] = node_labels

    raw_edges = diagram.get("edges")
    if isinstance(raw_edges, list):
        edges = []
        for edge in raw_edges:
            triplet = _edge_triplet(edge)
            if triplet is None:
                continue
            source = id_to_label.get(triplet[0], triplet[0])
            target = id_to_label.get(triplet[1], triplet[1])
            label = triplet[2] if len(triplet) > 2 else ""
            edges.append([source, target, label])
        diagram["edges"] = edges


def _normalize_diagrams(content):
    if not isinstance(content, dict):
        return content
    diagrams = content.get("diagrams")
    if not isinstance(diagrams, list):
        return content
    for diagram in diagrams:
        if isinstance(diagram, dict):
            _normalize_diagram(diagram)
    return content


def extract_page_information(
    image_path: str,
    prompt: str,
    temperature: float = TEMPERATURE,
) -> dict | list:
    content = _extract_json_from_messages(
        _build_image_messages(image_path, prompt), temperature
    )
    return _normalize_diagrams(content)


def chat_with_document(conversation_messages: list) -> str:
    return _retry_request(conversation_messages)
