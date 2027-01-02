"""What can run inside a terminal.

To support another program, write a module with a Provider subclass and add it
to PROVIDERS. A provider owns the entry `programs[key]` of a saved terminal.
"""
from ..i18n import tr


class Status:
    """A short remark shown next to an entry. level: ok, busy, off or bad."""

    def __init__(self, text, level="off"):
        self.text, self.level = text, level


class Field:
    """One editable value, or a list of them if `many`. `choices(ctx)` may
    offer (value dict, label) pairs."""

    def __init__(self, key, label, hint="", choices=None, many=False):
        self.key, self._label, self._hint, self.choices = key, label, hint, choices
        self.many = many

    @property
    def label(self):  # not before it is shown: the language may change
        return tr(self._label)

    @property
    def hint(self):
        return tr(self._hint)

    def empty(self):
        return [""] if self.many else ""


class Provider:
    key = ""
    label = ""
    icon = "❯"
    # Providers of one exclusive group replace each other in a terminal
    group = ""
    fields = ()

    def collect(self, procs):
        """Read the state of all running instances, once per snapshot."""
        return None

    def detect(self, term, ctx):
        """Entry for a live terminal, or None.

        term: pid, tty, cwd, foreground (argv), programs found so far."""
        return None

    def title(self, data, ctx=None):
        """What tells this entry from others of its kind, for the dashboard."""
        return self.label

    def describe(self, data, ctx=None):
        """The same in running text, where no icon shows the kind."""
        return f"{self.label}: {self.title(data, ctx)}"

    def status(self, data, ctx):
        """Status of a saved entry, compared with what runs now, or None."""
        return None

    def modern(self, data):
        """A copy of an entry in the form this version writes."""
        return dict(data)

    def validate(self, data):
        """Error message if the entry must not be used, else None."""
        return None

    def identity(self, data):
        """Something that recognises the same entry in a later save, or None."""
        return None

    def launch(self, data, ctx):
        """(shell command or None, note or None) for a restore."""
        return None, None


class Context:
    """Everything known about the running system at one moment."""

    def __init__(self, procs):
        self.procs = procs
        self.data, self.errors = {}, {}
        for p in PROVIDERS:
            try:
                self.data[p.key] = p.collect(procs)
            except Exception as e:  # one broken source must not stop the rest
                self.errors[p.key] = str(e) or type(e).__name__
                self.data[p.key] = None


def validate_programs(programs):
    for key, data in programs.items():
        if key in BY_KEY:
            if not isinstance(data, dict):
                return tr("{}：格式錯誤", BY_KEY[key].label)
            error = BY_KEY[key].validate(data)
            if error:
                return tr("{}：{}", BY_KEY[key].label, error)
    return None


from .tmux import Tmux  # noqa: E402
from .claude import Claude  # noqa: E402
from .agy import Agy  # noqa: E402
from .codex import Codex  # noqa: E402
from .command import Command  # noqa: E402

# Order matters: a provider may rely on entries found by earlier ones.
PROVIDERS = [Tmux(), Claude(), Agy(), Codex(), Command()]
BY_KEY = {p.key: p for p in PROVIDERS}
# Those that go on with a conversation; see conversation.py
CONVERSATIONS = ("claude", "agy", "codex")
