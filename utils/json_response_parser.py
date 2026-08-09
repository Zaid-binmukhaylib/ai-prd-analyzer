import json


def parse_json(raw_text: str):
    if not raw_text or not raw_text.strip():
        raise ValueError("Empty response: nothing to parse.")

    text = raw_text.strip()

    if text.startswith("```"):
        first_newline = text.find("\n")
        if first_newline != -1:
            text = text[first_newline + 1:]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
        text = text.strip()

    decoder = json.JSONDecoder()
    last_error = None

    for index, character in enumerate(text):
        if character not in "[{":
            continue
        try:
            value, _ = decoder.raw_decode(text, index)
        except json.JSONDecodeError as error:
            last_error = error
            continue
        if isinstance(value, (dict, list)):
            return value

    if last_error is None:
        raise ValueError("No JSON object or array found in response.")
    raise ValueError(f"Invalid JSON: {last_error}") from last_error
