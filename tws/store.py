"""The saved workspace and its history of snapshots."""
import contextlib
import copy
import fcntl
import glob
import hashlib
import json
import os
import re
import tempfile
import time

from .i18n import noop, tr
from .providers import BY_KEY, CONVERSATIONS, validate_programs

# Each kind of snapshot has its own allowance, so that autosaves never push out
# what the user saved. Snapshots named by the user are kept for good.
KEEP = {"": 50, "auto": 50, "reboot": 10}
FIRST_TITLE = noop("手動存檔")  # of a save that was never given a name


class Conflict(Exception):
    """The saved workspace was changed by someone else in the meantime."""


class Invalid(Exception):
    pass


def state_dir():
    return os.environ.get("TWS_STATE_DIR") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
        "terminator-workspace")


# --- Walking a state ------------------------------------------------------

def terminals(node, path=()):
    """Yield (path, terminal) depth first; path holds child indexes."""
    if node["type"] == "Terminal":
        yield path, node
    else:
        for i, child in enumerate(node["children"]):
            yield from terminals(child, path + (i,))


def all_terminals(state):
    """Yield (window, tab, path, terminal)."""
    for w in state["windows"]:
        for t in w["tabs"]:
            for path, term in terminals(t["layout"]):
                yield w, t, path, term


def window_label(w):
    return w.get("name") or w.get("auto_name") or tr("(未命名視窗)")


def tab_label(t, index=None):
    return t.get("name") or t.get("auto_name") or (
        f"Tab {index + 1}" if index is not None else tr("(未命名 tab)"))


def inner_panes(term):
    """Yield (window, number, pane) of tmux panes other than the shown one."""
    for w in (term["programs"].get("tmux") or {}).get("windows") or []:
        for n, pane in enumerate(w["panes"]):
            if not pane.get("shown"):
                yield w, n, pane


def all_programs(term):
    """Yield (key, data) for a terminal and every tmux pane behind it."""
    yield from term["programs"].items()
    for _, _, pane in inner_panes(term):
        yield from pane["programs"].items()


def describe(term, ctx=None):
    parts = [BY_KEY[k].describe(d, ctx) if k in BY_KEY else k
             for k, d in term["programs"].items()]
    return " + ".join(parts) or "shell"


def validate(state):
    """Raise Invalid unless every other function here can rely on the shape."""
    def need(ok, what):
        if not ok:
            raise Invalid(what)

    def text(value):
        return isinstance(value, str) and not any(ord(c) < 32 or ord(c) == 127 for c in value)

    def node(n):
        need(isinstance(n, dict), tr("分割資料格式錯誤"))
        if n.get("type") == "Terminal":
            need(text(n.get("cwd")) and n["cwd"].startswith("/"), tr("目錄必須是絕對路徑"))
            need(isinstance(n.get("programs"), dict), tr("programs 格式錯誤"))
            error = validate_programs(n["programs"])
            need(not error, error)
        else:
            need(n.get("type") in ("HPaned", "VPaned"), tr("未知的類型 {}", n.get("type")))
            need(isinstance(n.get("ratio"), (int, float)) and 0 <= n["ratio"] <= 1, tr("分割比例錯誤"))
            need(isinstance(n.get("children"), list) and len(n["children"]) == 2,
                 tr("分割必須有兩個子項目"))
            for c in n["children"]:
                node(c)

    need(isinstance(state, dict) and state.get("version") == 1, tr("不支援的存檔版本"))
    need(isinstance(state.get("windows"), list), tr("缺少 windows"))
    need(text(state.get("title", "")), tr("存檔名稱格式錯誤"))
    for w in state["windows"]:
        need(isinstance(w, dict) and text(w.get("name", "")), tr("視窗名稱格式錯誤"))
        for key in ("size", "position"):
            value = w.get(key)
            need(value is None or (isinstance(value, list) and len(value) == 2
                                   and all(isinstance(x, int) for x in value)), tr("視窗大小或位置格式錯誤"))
        need(isinstance(w.get("tabs"), list) and w["tabs"], tr("視窗沒有 tab"))
        for t in w["tabs"]:
            need(isinstance(t, dict) and text(t.get("name", "")), tr("tab 名稱格式錯誤"))
            node(t.get("layout"))
    return state


# --- Keeping what only the dashboard knows --------------------------------

def shape(tab):
    return [path for path, _ in terminals(tab["layout"])]


def _unique_pairs(old, new, match):
    """Pairs that are each other's only candidate."""
    forward = {i: [j for j, n in enumerate(new) if match(o, n)] for i, o in enumerate(old)}
    used = [j for js in forward.values() for j in js]
    return [(i, js[0]) for i, js in forward.items() if len(js) == 1 and used.count(js[0]) == 1]


def sessions(window):
    """What recognises the work inside a window beyond doubt."""
    return {(k, BY_KEY[k].identity(d)) for *_, t in all_terminals({"windows": [window]})
            for k, d in all_programs(t) if k in CONVERSATIONS + ("tmux",)}


def counterpart(state, window):
    """Number of the saved window that most likely is the given one, or None:
    it shares a conversation or tmux session, or else has the same name."""
    wanted = sessions(window)
    shared = [len(wanted & sessions(w)) for w in state["windows"]]
    if any(shared):
        return shared.index(max(shared))
    return next((i for i, w in enumerate(state["windows"])
                 if w.get("name") and w["name"] == window.get("name")), None)


def tab_counterpart(state, tab, number=None):
    """(window, tab) numbers of the same tab in the save, or None: it shares a
    session, or else it is in window `number` and has the same name."""
    wanted = sessions({"tabs": [tab]})
    shared = [(len(wanted & sessions({"tabs": [t]})), n == number, -n, -i)
              for n, w in enumerate(state["windows"]) for i, t in enumerate(w["tabs"])]
    best = max(shared, default=(0,))
    if best[0]:
        return -best[2], -best[3]
    if number is not None and tab.get("name"):
        for i, t in enumerate(state["windows"][number]["tabs"]):
            if t.get("name") == tab["name"]:
                return number, i
    return None


def carry_over(old, new):
    """Copy names and custom commands from the previous save into a fresh one.

    Only where a terminal is recognised beyond doubt. Returns remarks about
    everything that was left behind (it is still in the snapshot).
    """
    olds, news = list(all_terminals(old)), list(all_terminals(new))

    def same_id(key):
        def match(o, n):
            a, b = o[3]["programs"].get(key), n[3]["programs"].get(key)
            return bool(a and b) and BY_KEY[key].identity(a) == BY_KEY[key].identity(b)
        return match

    def same_place(o, n):
        a, b = o[1].get("name"), n[1].get("name")
        return o[2] == n[2] and o[3]["cwd"] == n[3]["cwd"] and (a == b or not a or not b)

    pairs, left, right = [], list(range(len(olds))), list(range(len(news)))

    def same_tab(o, n):
        """A command may have left its directory, so that alone is no reason to
        lose it: the pane counts as the same if the rest of its tab is."""
        if "command" not in o[3]["programs"] or o[2] != n[2] or shape(o[1]) != shape(n[1]):
            return False
        a, b = o[1].get("name"), n[1].get("name")
        linked = any(olds[i][1] is o[1] and news[j][1] is n[1] for i, j in pairs)
        return linked or bool(a and a == b)

    for match in (*map(same_id, CONVERSATIONS), same_id("tmux"), same_place, same_tab):
        for i, j in _unique_pairs([olds[i] for i in left], [news[j] for j in right], match):
            pairs.append((left[i], right[j]))
        left = [i for i in left if i not in {p[0] for p in pairs}]
        right = [j for j in right if j not in {p[1] for p in pairs}]

    remarks, carried = [], set()
    for i, j in pairs:
        target = news[j][3]["programs"]
        for key, data in olds[i][3]["programs"].items():
            provider = BY_KEY.get(key)
            if provider and key != "command":
                continue  # detected fresh: what runs now is the truth
            if key == "command" and any(k in target for k in CONVERSATIONS):
                continue
            target.setdefault(key, copy.deepcopy(data))
            if key == "command":
                # It was written for the directory it starts in
                news[j][3]["cwd"] = olds[i][3]["cwd"]
            carried.add((i, key))

    for level, label in ((0, tr("視窗")), (1, "tab")):
        links = {}
        for i, j in pairs:
            links.setdefault(id(olds[i][level]), (olds[i][level], {}))[1][id(news[j][level])] = news[j][level]
        targets = [t for _, ts in links.values() for t in ts]
        seen = set()
        for entry in olds:
            o = entry[level]
            if not o.get("name") or id(o) in seen:
                continue
            seen.add(id(o))
            found = links.get(id(o), (o, {}))[1]
            n = next(iter(found.values())) if len(found) == 1 else None
            if n is None or targets.count(id(n)) != 1:
                if not any(x[level].get("name") == o["name"] for x in news):
                    remarks.append(tr("{}名稱「{}」沒有帶入新存檔", label, o["name"]))
            elif not n.get("name"):
                n["name"] = o["name"]
            elif n["name"] != o["name"]:
                remarks.append(tr("{}名稱「{}」已由執行中的名稱「{}」取代", label, o["name"], n["name"]))
    for i, (w, t, _, term) in enumerate(olds):
        if "command" in term["programs"] and (i, "command") not in carried:
            remarks.append(tr("{} / {} 的自訂指令沒有帶入新存檔：{}", window_label(w), tab_label(t),
                              BY_KEY["command"].describe(term["programs"]["command"])))
    return remarks


# --- Changing splits ------------------------------------------------------

def split(term, kind):
    """Turn a terminal, in place, into a split of itself and a new shell."""
    new = {"type": "Terminal", "cwd": term["cwd"], "programs": {}}
    if term.get("profile"):
        new["profile"] = term["profile"]
    old = dict(term)
    term.clear()
    term.update(type=kind, ratio=0.5, children=[old, new])
    return new


def remove(node, term):
    """Take a terminal out of a layout, in place; its neighbour gets the room.
    Returns whether it was found below a split."""
    for i, child in enumerate(node.get("children", ())):
        if child is term:
            other = node["children"][1 - i]
            node.clear()
            node.update(other)
            return True
        if remove(child, term):
            return True
    return False


# --- Comparing ------------------------------------------------------------

def outline(state):
    """Readable lines that describe a state, for comparing two of them."""
    lines = []
    for n, w in enumerate(state["windows"], 1):
        lines.append(tr("視窗 {}: {}", n, w.get("name") or tr("(未命名)")))
        for i, t in enumerate(w["tabs"], 1):
            lines.append(f"  tab {i}: {t.get('name') or tr('(未命名)')}")

            def walk(node, indent):
                if node["type"] == "Terminal":
                    lines.append(f"{indent}{describe(node)}  {node['cwd']}")
                    for key in node["programs"]:
                        if key in CONVERSATIONS:
                            lines.append(f"{indent}  session {node['programs'][key].get('session_id')}")
                    for w, n, pane in inner_panes(node):
                        lines.append(f"{indent}  [{w['index']}.{n}] {describe(pane)}  {pane['cwd']}")
                        for key, data in pane["programs"].items():
                            if key in CONVERSATIONS:
                                lines.append(f"{indent}    session {data['session_id']}")
                else:
                    side = tr("左右") if node["type"] == "HPaned" else tr("上下")
                    lines.append(tr("{}{}分割 {:.0%}", indent, side, node["ratio"]))
                    for c in node["children"]:
                        walk(c, indent + "  ")
            walk(t["layout"], "    ")
    return lines


def diff(old, new):
    import difflib
    return [d for d in difflib.unified_diff(outline(old), outline(new), lineterm="", n=2)
            if not d.startswith(("---", "+++"))]


# --- Files ----------------------------------------------------------------

def private_dir(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def write_private(path, text):
    """Replace a file in one step; it is never readable by others."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")  # mode 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def dumps(data):
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


class Store:
    """The user's saves are current.json, the first one, and saves/*.json; only
    the user changes them. One of them is active: the one shown, edited and
    saved to. auto.json belongs to autosave."""

    FIRST = "current"

    def __init__(self, folder=None):
        self.folder = private_dir(folder or state_dir())
        self.save_dir = private_dir(os.path.join(self.folder, "saves"))
        self.auto_path = os.path.join(self.folder, "auto.json")
        self.snapshot_dir = private_dir(os.path.join(self.folder, "snapshots"))
        self._known = {}  # path -> (time and size, description), for saves()
        # Kept here, so that another program cannot change it under an edit
        self.active = self._last_active()

    # --- several saves

    def _file(self, key):
        return os.path.join(self.folder, "current.json") if key == self.FIRST \
            else os.path.join(self.save_dir, key + ".json")

    @property
    def path(self):
        return self._file(self.active)

    def _last_active(self):
        try:
            with open(os.path.join(self.folder, "active"), encoding="utf-8") as f:
                key = f.read().strip()
        except (OSError, ValueError):
            key = self.FIRST
        if re.fullmatch(r"[0-9-]+|current", key) and os.path.exists(self._file(key)):
            return key
        found = self.saves()
        return found[0]["key"] if found else self.FIRST

    def saves(self):
        """What there is to choose from, the one saved last first."""
        found = []
        for path in [self._file(self.FIRST)] + glob.glob(
                os.path.join(glob.escape(self.save_dir), "*.json")):
            try:
                info = os.stat(path)
                stamp = info.st_mtime_ns, info.st_size
                if self._known.get(path, (None,))[0] != stamp:
                    self._known[path] = stamp, self._describe(path)
                found.append(self._known[path][1])
            except OSError:
                continue
        return sorted(found, key=lambda s: (s["saved_at"], s["key"]), reverse=True)

    def _describe(self, path):
        key = os.path.basename(path)[:-5]
        try:
            with open(path, encoding="utf-8") as f:
                state = validate(json.load(f))
        except (ValueError, Invalid):
            return {"key": key, "title": tr("（已損壞）"), "saved_at": "", "windows": None}
        return {"key": key, "title": state.get("title") or tr(FIRST_TITLE),
                "saved_at": str(state.get("saved_at", "")), "windows": len(state["windows"])}

    def title(self):
        return next((s["title"] for s in self.saves() if s["key"] == self.active), tr(FIRST_TITLE))

    def find(self, title):
        return next((s["key"] for s in self.saves() if s["title"] == title), None)

    def unique(self, title):
        """The title, with a number behind it if there is such a save already."""
        name, n = title, 2
        while self.find(name):
            name, n = f"{title} ({n})", n + 1
        return name

    def switch(self, key):
        if not os.path.exists(self._file(key)):
            raise Invalid(tr("這份存檔已經不在了"))
        self.active = key
        write_private(os.path.join(self.folder, "active"), key + "\n")

    def create(self, state, title):
        """Keep a state as another save, which becomes the active one."""
        state = dict(state, title=title)
        validate(state)
        with self._locked():
            if self.find(title):
                raise Invalid(tr("已經有一份存檔叫「{}」", title))
            first = not self.saves()
            key = self.FIRST if first else time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 10**9:09d}"
            write_private(self._file(key), dumps(state))
            self.switch(key)
        return key

    def rename(self, title):
        with self._locked():
            if self.find(title) not in (None, self.active):
                raise Invalid(tr("已經有一份存檔叫「{}」", title))
            state, _ = self.load()
            if state is None:
                raise Invalid(tr("目前沒有存檔"))
            state["title"] = title
            write_private(self.path, dumps(validate(state)))

    def delete(self):
        """Delete the active save, keeping it as a snapshot."""
        with self._locked():
            data, _ = self._read(self.path)
            if data is not None:
                try:
                    self._snapshot(validate(json.loads(data)), noop("刪除前"))
                    os.unlink(self.path)
                except (ValueError, Invalid):  # cannot be read: at least do not lose it
                    os.replace(self.path, self.path + ".damaged")
                self._prune()
            found = self.saves()
            if found:
                self.switch(found[0]["key"])
            else:
                self.active = self.FIRST

    # --- reading and writing

    def _read(self, path):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except FileNotFoundError:
            return None, None
        return data, hashlib.sha256(data).hexdigest()

    def digest(self):
        return self._read(self.path)[1]

    def load(self, auto=False, key=None):
        """(state or None, digest) of the active save, of the one with this key
        or of the autosave. Raises Invalid for a damaged file."""
        data, digest = self._read(self.auto_path if auto else self._file(key or self.active))
        if data is None:
            return None, None
        try:
            return validate(json.loads(data)), digest
        except ValueError as e:
            raise Invalid(tr("存檔不是有效的 JSON：{}", e))

    def write(self, state, expected, reason):
        """Store a state for the user, keeping the previous one as a snapshot.

        expected: digest of the version the new state is based on.
        """
        validate(state)
        with self._locked():
            data, digest = self._read(self.path)
            if digest != expected:
                raise Conflict(tr("存檔已被其他程式更新"))
            if data is not None:
                old = json.loads(data)
                self._snapshot(old, f"{reason}前")
                if old.get("title") and "title" not in state:
                    state = dict(state, title=old["title"])
            write_private(self.path, dumps(state))
            self._prune()
        return self.digest()

    def write_auto(self, state, old, kind, reason):
        """Replace the autosave. Returns the snapshot made of the old one."""
        validate(state)
        with self._locked():
            path = self._snapshot(old, reason, kind=kind) if old else None
            write_private(self.auto_path, dumps(state))
            self._prune()
        return path

    @contextlib.contextmanager
    def _locked(self):
        with open(os.path.join(self.folder, "lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def _snapshot(self, state, reason, name="", kind=""):
        base = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 10**9:09d}"
        path = os.path.join(self.snapshot_dir, base + ".json")
        write_private(path, dumps({"created": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                   "reason": reason, "name": name, "kind": kind, "state": state}))
        return path

    def snapshot(self, name):
        state, _ = self.load()
        if state is None:
            raise Invalid(tr("目前沒有存檔"))
        return self._snapshot(state, noop("手動建立"), name)

    def snapshots(self):
        """Newest first; damaged files are left out."""
        found = []
        for path in sorted(glob.glob(os.path.join(glob.escape(self.snapshot_dir), "*.json")),
                           reverse=True):
            try:
                with open(path, encoding="utf-8") as f:
                    snap = json.load(f)
                validate(snap["state"])
            except (OSError, ValueError, KeyError, TypeError, Invalid):
                continue
            found.append(dict(snap, path=path))
        return found

    def rename_snapshot(self, path, name):
        with open(path, encoding="utf-8") as f:
            snap = json.load(f)
        snap.update(name=name, kind="")  # named by the user: keep it for good
        write_private(path, dumps(snap))

    def _prune(self):
        unnamed = [s for s in self.snapshots() if not s.get("name")]
        for kind, keep in KEEP.items():
            for s in [s for s in unnamed if s.get("kind", "") == kind][keep:]:
                os.unlink(s["path"])
