import re

_DIACRITICS = re.compile(r"[ً-ْٰ]")


def normalize_arabic(text: str) -> str:
    text = " ".join(text.split()).lower()
    text = _DIACRITICS.sub("", text)
    return (
        text.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ى", "ي")
        .replace("ة", "ه")
    )
