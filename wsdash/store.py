"""The saved workspace and its history of snapshots."""
import contextlib
import copy
import fcntl
import glob
import hashlib
import json
import os
import tempfile
import time

from .providers import BY_KEY, validate_programs

# Each kind of snapshot has its own allowance, so that autosaves never push out
# what the user saved. Snapshots named by the user are kept for good.
KEEP = {"": 50, "auto": 50, "reboot": 10}


class Conflict(Exception):
    """The saved workspace was changed by someone else in the meantime."""


class Invalid(Exception):
    pass


def state_dir():
    return os.environ.get("WSDASH_STATE_DIR") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"),
        "workspace-dashboard")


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
    return w.get("name") or w.get("auto_name") or "(未命名視窗)"


def tab_label(t, index=None):
    return t.get("name") or t.get("auto_name") or (
        f"Tab {index + 1}" if index is not None else "(未命名 tab)")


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
        need(isinstance(n, dict), "分割資料格式錯誤")
        if n.get("type") == "Terminal":
            need(text(n.get("cwd")) and n["cwd"].startswith("/"), "目錄必須是絕對路徑")
            need(isinstance(n.get("programs"), dict), "programs 格式錯誤")
            error = validate_programs(n["programs"])
            need(not error, error)
        else:
            need(n.get("type") in ("HPaned", "VPaned"), f"未知的類型 {n.get('type')}")
            need(isinstance(n.get("ratio"), (int, float)) and 0 <= n["ratio"] <= 1, "分割比例錯誤")
            need(isinstance(n.get("children"), list) and len(n["children"]) == 2,
                 "分割必須有兩個子項目")
            for c in n["children"]:
                node(c)

    need(isinstance(state, dict) and state.get("version") == 1, "不支援的存檔版本")
    need(isinstance(state.get("windows"), list), "缺少 windows")
    for w in state["windows"]:
        need(isinstance(w, dict) and text(w.get("name", "")), "視窗名稱格式錯誤")
        for key in ("size", "position"):
            value = w.get(key)
            need(value is None or (isinstance(value, list) and len(value) == 2
                                   and all(isinstance(x, int) for x in value)), "視窗大小或位置格式錯誤")
        need(isinstance(w.get("tabs"), list) and w["tabs"], "視窗沒有 tab")
        for t in w["tabs"]:
            need(isinstance(t, dict) and text(t.get("name", "")), "tab 名稱格式錯誤")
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
            for k, d in all_programs(t) if k in ("claude", "tmux")}


def counterpart(state, window):
    """Number of the saved window that most likely is the given one, or None:
    it shares a Claude or tmux session, or else has the same name."""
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

    for match in (same_id("claude"), same_id("tmux"), same_place, same_tab):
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
            if key == "command" and "claude" in target:
                continue
            target.setdefault(key, copy.deepcopy(data))
            if key == "command":
                # It was written for the directory it starts in
                news[j][3]["cwd"] = olds[i][3]["cwd"]
            carried.add((i, key))

    for level, label in ((0, "視窗"), (1, "tab")):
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
                    remarks.append(f"{label}名稱「{o['name']}」沒有帶入新存檔")
            elif not n.get("name"):
                n["name"] = o["name"]
            elif n["name"] != o["name"]:
                remarks.append(f"{label}名稱「{o['name']}」已由執行中的名稱「{n['name']}」取代")
    for i, (w, t, _, term) in enumerate(olds):
        if "command" in term["programs"] and (i, "command") not in carried:
            remarks.append(f"{window_label(w)} / {tab_label(t)} 的自訂指令沒有帶入新存檔："
                           f"{BY_KEY['command'].describe(term['programs']['command'])}")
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
        lines.append(f"視窗 {n}: {w.get('name') or '(未命名)'}")
        for i, t in enumerate(w["tabs"], 1):
            lines.append(f"  tab {i}: {t.get('name') or '(未命名)'}")

            def walk(node, indent):
                if node["type"] == "Terminal":
                    lines.append(f"{indent}{describe(node)}  {node['cwd']}")
                    for key in node["programs"]:
                        if key == "claude":
                            lines.append(f"{indent}  session {node['programs'][key].get('session_id')}")
                    for w, n, pane in inner_panes(node):
                        lines.append(f"{indent}  [{w['index']}.{n}] {describe(pane)}  {pane['cwd']}")
                        for key, data in pane["programs"].items():
                            if key == "claude":
                                lines.append(f"{indent}    session {data['session_id']}")
                else:
                    side = "左右" if node["type"] == "HPaned" else "上下"
                    lines.append(f"{indent}{side}分割 {node['ratio']:.0%}")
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
    """current.json belongs to the user: only saving, editing and going back to
    a snapshot change it. auto.json belongs to autosave."""

    def __init__(self, folder=None):
        self.folder = private_dir(folder or state_dir())
        self.path = os.path.join(self.folder, "current.json")
        self.auto_path = os.path.join(self.folder, "auto.json")
        self.snapshot_dir = private_dir(os.path.join(self.folder, "snapshots"))

    def _read(self, path):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except FileNotFoundError:
            return None, None
        return data, hashlib.sha256(data).hexdigest()

    def digest(self):
        return self._read(self.path)[1]

    def load(self, auto=False):
        """(state or None, digest). Raises Invalid for a damaged file."""
        data, digest = self._read(self.auto_path if auto else self.path)
        if data is None:
            return None, None
        try:
            return validate(json.loads(data)), digest
        except ValueError as e:
            raise Invalid(f"存檔不是有效的 JSON：{e}")

    def write(self, state, expected, reason):
        """Store a state for the user, keeping the previous one as a snapshot.

        expected: digest of the version the new state is based on.
        """
        validate(state)
        with self._locked():
            data, digest = self._read(self.path)
            if digest != expected:
                raise Conflict("存檔已被其他程式更新")
            if data is not None:
                self._snapshot(json.loads(data), f"{reason}前")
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
            raise Invalid("目前沒有存檔")
        return self._snapshot(state, "手動建立", name)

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
