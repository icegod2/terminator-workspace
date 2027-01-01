"""A safety net for unexpected reboots, saved periodically in the background.

It lives beside the user's own save and never touches it. The last autosave of
the previous boot is set aside before the first one of this boot is written.
"""
import json
import os
import re
import time

from .capture import boot_id, capture, new_state
from .i18n import noop, tr
from .store import Invalid, carry_over, private_dir, write_private

# Restored terminals need a moment before they show what they will run
SETTLE_SECONDS = 120


def _path(store):
    return os.path.join(store.folder, "autosave.json")


def read(store):
    try:
        with open(_path(store), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def update(store, **values):
    private_dir(store.folder)
    write_private(_path(store), json.dumps(dict(read(store), **values), ensure_ascii=False) + "\n")


def fingerprint(state):
    """What counts as a change. Sizes, titles and foreground programs do not."""
    def programs(entry):
        return {k: v for k, v in entry["programs"].items() if k != "tmux"}

    def terminal(t):
        tmux = t["programs"].get("tmux")
        if not tmux:
            return [t["cwd"], programs(t)]
        # Which pane is shown is no change, so all of them are treated alike
        return [tmux["session"], [
            [w["index"], w["name"], re.sub(r"[^{}\[\]]", "", w["layout"]),
             [[t["cwd"], programs(t)] if p.get("shown") else [p["cwd"], programs(p)]
              for p in w["panes"]]]
            for w in tmux.get("windows") or []] or [t["cwd"], programs(t)]]

    def node(n):
        if n["type"] == "Terminal":
            return terminal(n)
        return [n["type"], [node(c) for c in n["children"]]]

    return json.dumps([[w.get("name"), [[t.get("name"), node(t["layout"])] for t in w["tabs"]]]
                       for w in state["windows"]], sort_keys=True)


def from_earlier_boot(state):
    if state.get("boot_id"):
        return state["boot_id"] != boot_id()
    try:  # saved before boot ids were recorded
        saved = time.mktime(time.strptime(state["saved_at"][:19], "%Y-%m-%dT%H:%M:%S"))
    except (KeyError, TypeError, ValueError):
        return False
    with open("/proc/stat") as f:
        booted = next(int(line.split()[1]) for line in f if line.startswith("btime"))
    return saved < booted


def before_reboot(store):
    """What was autosaved last before this boot, or None."""
    try:
        state, _ = store.load(auto=True)
        if state and from_earlier_boot(state):
            return state  # nothing was autosaved since
    except (Invalid, OSError):
        pass
    meta = read(store)
    if meta.get("rotated_boot") != boot_id():
        return None
    return next((s["state"] for s in store.snapshots() if s["path"] == meta.get("rotated_path")), None)


def offer(store):
    """The state to offer after a reboot, until restored or dismissed."""
    return None if read(store).get("dismissed_boot") == boot_id() else before_reboot(store)


def dismiss(store):
    update(store, dismissed_boot=boot_id())


def restored(store):
    update(store, dismissed_boot=boot_id(), not_before=time.time() + SETTLE_SECONDS)


def sources(store):
    """Everything that can be restored: [(key, label, state)], the user's first."""
    found, others = [], []
    for s in store.saves():
        if s["key"] != store.active and s["windows"]:
            others.append(("save:" + s["key"], tr("手動存檔「{}」", s["title"]),
                           lambda key=s["key"]: store.load(key=key)[0]))
    for key, label, load in (
            ("manual", tr("手動存檔「{}」", store.title()), lambda: store.load()[0]), *others,
            ("reboot", tr("重開機前的自動儲存"), lambda: before_reboot(store)),
            ("auto", tr("最近的自動儲存"), lambda: store.load(auto=True)[0])):
        try:
            state = load()
        except (Invalid, OSError):
            continue
        if state and state["windows"] and not (key == "auto" and from_earlier_boot(state)):
            when = str(state.get("saved_at", ""))[:16].replace("T", " ")
            found.append((key, tr("{}（{}，{} 個視窗）", label, when, len(state["windows"])), state))
    return found


def run(store):
    """One round. Returns (saved?, explanation)."""
    if time.time() < (read(store).get("not_before") or 0):
        return False, noop("剛還原，稍後再存")
    found = capture()
    if not found["windows"]:
        return False, noop("沒有可讀取的 Terminator 視窗")
    if found["problems"]:
        return False, tr("未儲存：") + tr("；").join(found["problems"])
    state = new_state(found["windows"])
    try:  # names and commands that only the user's save knows
        manual, _ = store.load()
        if manual:
            carry_over(manual, state)
    except (Invalid, OSError):
        pass
    try:
        old, _ = store.load(auto=True)
    except Invalid:
        os.replace(store.auto_path, store.auto_path + ".damaged")
        old = None
    if old and from_earlier_boot(old):
        path = store.write_auto(state, old, "reboot", noop("重開機前的自動儲存"))
        update(store, rotated_boot=boot_id(), rotated_path=path)
    elif old and fingerprint(old) == fingerprint(state):
        return False, noop("沒有變動")
    else:
        store.write_auto(state, old, "auto", noop("自動儲存"))
    return True, noop("已儲存")


def run_and_record(store):
    try:
        saved, text = run(store)
    except Exception as e:
        saved, text = False, tr("未儲存：{}", e or type(e).__name__)
    update(store, last_run=time.time(), last_result=text)
    return saved, text
