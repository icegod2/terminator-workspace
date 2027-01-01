"""Texts are written in Chinese in the program; english.py translates them."""
from .english import ENGLISH

LANGUAGES = {"zh": "中文", "en": "English"}
current = "zh"


def set_language(name):
    global current
    current = name if name in LANGUAGES else "zh"


def tr(text, *values):
    """The text in the chosen language, with the values put in for its {}.

    A translation may be a pair for one and for several; the first value that
    is a whole number decides. A text without a translation is left as it is."""
    if current == "en":
        text = ENGLISH.get(text, text)
        if isinstance(text, tuple):
            text = text[next((v for v in values if type(v) is int), 2) != 1]
    return text.format(*values) if values else text


def noop(text):
    """Marks a text that is stored as it is and translated when it is shown."""
    return text
