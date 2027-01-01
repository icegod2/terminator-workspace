"""What the user chose for the dashboard itself: language, colors, top bar."""
import json
import os

from . import i18n, theme
from .store import private_dir, state_dir, write_private


def system_language():
    """The language of the desktop, as far as there is a translation."""
    chosen = next(filter(None, map(os.environ.get, ("LC_ALL", "LC_MESSAGES", "LANG"))), "")
    return "zh" if chosen.startswith("zh") else "en"


DEFAULTS = {"language": system_language(), "theme": "nord", "tray": True}
ALLOWED = {"language": i18n.LANGUAGES, "theme": theme.THEMES, "tray": (True, False)}
values = dict(DEFAULTS)


def _path():
    return os.path.join(state_dir(), "settings.json")


def _use():
    i18n.set_language(values["language"])
    theme.current = values["theme"]


def load():
    """Read and use the settings; anything unusable falls back to the default."""
    try:
        with open(_path(), encoding="utf-8") as f:
            found = json.load(f)
    except (OSError, ValueError):
        found = {}
    found = found if isinstance(found, dict) else {}
    for key, default in DEFAULTS.items():
        value = found.get(key)
        values[key] = value if type(value) is type(default) and value in ALLOWED[key] else default
    _use()


def change(key, value):
    """Use a setting at once, then store it. Raises OSError if it cannot be."""
    values[key] = value
    _use()
    private_dir(state_dir())
    write_private(_path(), json.dumps(values, indent=2) + "\n")
