"""Save periodically, but never at the cost of a save that is still needed.

Autosave stands back ("is on hold") after a reboot until the workspace of the
previous boot was restored or dismissed, and after edits that describe
something else than what is running.
"""
import json
import os
import re
import time

from .capture import boot_id, capture, new_state
from .store import carry_over, private_dir, terminals, write_private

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


def fingerprint(state, names=True):
    """What counts as a change. Sizes, titles and foreground programs do not."""
    def programs(entry):
        found = {k: v for k, v in entry["programs"].items() if k != "tmux"}
        return found if names else {k: v for k, v in found.items() if k != "command"}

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

    return json.dumps([[w.get("name") if names else "",
                        [[t.get("name") if names else "", node(t["layout"])] for t in w["tabs"]]]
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


def protect(store, state):
    """Keep the last save of the previous boot under a name, once per boot."""
    if from_earlier_boot(state) and read(store).get("protected_boot") != boot_id():
        store.snapshot(f"重開機前（{str(state.get('saved_at', ''))[:16].replace('T', ' ')}）", "reboot")
        update(store, protected_boot=boot_id())


def hold_reason(store, state):
    """Why autosave must not replace this state, or None."""
    meta = read(store)
    if state and from_earlier_boot(state) and meta.get("accepted_boot") != boot_id():
        return "這是重開機前的存檔，還原或略過之前不會自動覆蓋"
    return meta.get("paused")


def release(store, settle=False):
    """Saved, restored or dismissed: autosave may go on."""
    update(store, accepted_boot=boot_id(), paused=None,
           not_before=time.time() + SETTLE_SECONDS if settle else 0)


def note_edit(store, old, new):
    """Names and custom commands survive an autosave; other edits would not."""
    if not old or fingerprint(old, names=False) != fingerprint(new, names=False):
        update(store, paused="存檔經過編輯，和執行中的視窗不同")


def run(store):
    """One round. Returns (saved?, explanation)."""
    old, digest = store.load()
    if old:
        protect(store, old)
    reason = hold_reason(store, old)
    if reason:
        return False, f"暫停中：{reason}"
    if time.time() < (read(store).get("not_before") or 0):
        return False, "剛還原，稍後再存"
    found = capture()
    if not found["windows"]:
        return False, "沒有可讀取的 Terminator 視窗"
    if found["problems"]:
        return False, "未儲存：" + "；".join(found["problems"])
    state = new_state(found["windows"])
    if old:
        carry_over(old, state)
        if fingerprint(old) == fingerprint(state) and not from_earlier_boot(old):
            return False, "沒有變動"
    # A conflict means somebody saved or edited just now; that version stays
    store.write(state, digest, "自動儲存")
    return True, "已儲存"


def run_and_record(store):
    try:
        saved, text = run(store)
    except Exception as e:
        saved, text = False, f"未儲存：{e or type(e).__name__}"
    update(store, last_run=time.time(), last_result=text)
    return saved, text
