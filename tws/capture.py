"""The save flow: ask Terminator for its layout, then add what runs where.

Terminals are joined to programs by pid and tty only, never by guessing.
"""
import glob
import json
import os
import socket
import time

from . import procs as P
from .i18n import noop, tr
from .providers import BY_KEY, PROVIDERS, Context
from .store import terminals

PROFILE_PREFIX = "tws"


def runtime_dir():  # must agree with plugin/terminator_workspace.py
    return os.environ.get("TWS_RUNTIME_DIR") or os.path.join(
        os.environ.get("XDG_RUNTIME_DIR") or os.path.expanduser("~/.cache"),
        "terminator-workspace")


def ask(path, timeout=3.0):
    """What the plugin tells. Newer versions of Terminator load every plugin
    again for each terminal they open, which cuts off whoever is waiting."""
    try:
        return ask_once(path, timeout)
    except ConnectionResetError:
        for _ in range(10):
            time.sleep(0.1)
            try:
                return ask_once(path, timeout)
            except (ConnectionError, FileNotFoundError):
                pass  # cut off again, or between closing and opening
        raise


def ask_once(path, timeout):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(path)
        data = b""
        while True:
            part = s.recv(65536)
            if not part:
                break
            data += part
    answer = json.loads(data)
    if answer.get("error"):
        raise RuntimeError(answer["error"])
    if answer.get("protocol") != 1:
        raise RuntimeError(tr("外掛版本不符，請重新執行 install.sh"))
    return answer


def show(terminator, shell):
    """Open the tab with this shell. True, False if it is not there, or None
    if the plugin is too old to know how."""
    return request(terminator, str(shell))


def focus(terminator, xid):
    """Let a terminal in this window have the keyboard, if none has it."""
    return request(terminator, f"window {xid}")


def request(terminator, text):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(3.0)
            s.connect(os.path.join(runtime_dir(), f"{terminator}.show"))
            s.sendall(text.encode())
            return s.recv(8) == b"ok"
    except (FileNotFoundError, ConnectionRefusedError):
        return None


def boot_id():
    with open("/proc/sys/kernel/random/boot_id") as f:
        return f.read().strip()


def original_profile(name):
    """Restored terminals run in a generated profile named tws:N:original."""
    parts = (name or "default").split(":", 2)
    return parts[2] if len(parts) == 3 and parts[1].isdigit() else name or "default"


def enrich(term, ctx):
    """Turn a terminal reported by the plugin into a saved one, in place."""
    pid = term.pop("pid", None)
    shell = ctx.procs.get(pid)
    fg = P.foreground(ctx.procs, pid)
    found = {"pid": pid, "tty": shell["tty"] if shell else None, "warnings": [], "programs": {},
             "cwd": (P.cwd(fg["pid"]) if fg else None) or term.get("cwd") or os.path.expanduser("~"),
             "foreground": P.cmdline(fg["pid"]) if fg else [], "comm": fg["comm"] if fg else ""}
    if shell and found["tty"]:
        for p in PROVIDERS:
            data = p.detect(found, ctx)
            if data:
                found["programs"][p.key] = data
    plain = found["comm"] in P.SHELLS or not found["comm"]
    term.update(cwd=found["cwd"], programs=found["programs"],
                profile=original_profile(term.get("profile")),
                foreground=[] if plain else found["foreground"])
    return found["warnings"]


def unattached(ctx):
    """Terminals, as they would be saved, for tmux sessions shown nowhere."""
    found, tmux = [], ctx.data["tmux"] or {}
    shown = set((tmux.get("clients") or {}).values())
    for sid, session in (tmux.get("sessions") or {}).items():
        if sid in shown:
            continue
        term = {"cwd": os.path.expanduser("~"), "warnings": []}
        data = BY_KEY["tmux"].record(session, term, ctx)
        if not data:
            continue
        programs = {"tmux": data}
        for p in PROVIDERS:
            other = p.detect(term, ctx) if p.key != "tmux" else None
            if other:
                programs[p.key] = other
        plain = term["comm"] in P.SHELLS or not term["comm"]
        found.append({"type": "Terminal", "cwd": term["cwd"], "programs": programs,
                      "foreground": [] if plain else term["foreground"]})
    return found


def capture():
    """Returns {"windows", "keys", "places", "partial", "problems",
    "warnings", "ctx"}.

    keys: one value per window that stays the same while the window is open.
    places: one per window, how to find it on the desktop; never saved.
    partial: the keys of windows of which some terminals cannot be seen.
    problems: reasons why the result is incomplete; warnings: minor remarks.
    """
    procs = P.read_all()
    ctx = Context(procs)
    windows, keys, places, partial, problems, warnings = [], [], [], set(), [], []
    for name, error in ctx.errors.items():
        problems.append(tr("無法讀取 {}：{}", name, error))
    answered = set()
    for path in sorted(glob.glob(os.path.join(glob.escape(runtime_dir()), "*.sock"))):
        stem = os.path.basename(path)[:-5]
        if not stem.isdigit() or int(stem) not in procs:
            continue  # left behind by a Terminator that crashed
        try:
            answer = ask(path)
        except ConnectionRefusedError:
            continue
        except (OSError, ValueError, RuntimeError) as e:
            problems.append(tr("Terminator（PID {}）沒有正確回應：{}", stem, e))
            answered.add(int(stem))
            continue
        answered.add(answer["pid"])
        for win in answer["windows"]:
            key = next(t["pid"] for _, t in terminals(win["tabs"][0]["layout"]))
            if win.pop("zoomed", False):
                partial.add(key)
                problems.append(tr("視窗「{}」有放大中的窗格，看不到其他窗格；請先還原大小", win["name"] or win["auto_name"]))
            places.append({"terminator": answer["pid"], "xid": win.pop("xid", None),
                           "position": win.get("position"), "size": win.get("size"),
                           "shells": [x["pid"] for t in win["tabs"] for _, x in terminals(t["layout"])]})
            windows.append(win)
            keys.append(key)
    for pid in P.terminators(procs):
        if pid not in answered:
            problems.append(tr("Terminator（PID {}）尚未載入外掛；請在其中開一個新分頁或分割，若仍無效再重新開啟", pid))
    for w in windows:
        for t in w["tabs"]:
            for _, term in terminals(t["layout"]):
                for text in enrich(term, ctx):
                    warnings.append(tr(
                        "{} / {}：{}", w["name"] or w["auto_name"],
                        t["name"] or t["auto_name"] or tr("(未命名)"), text))
    return {"windows": windows, "keys": keys, "places": places, "partial": partial,
            "problems": problems, "warnings": warnings, "ctx": ctx}


def new_state(windows):
    return {"version": 1, "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            "boot_id": boot_id(), "windows": windows}


def save(store, partial=False, title=None):
    """Capture and store, as a new save if a title is given. Returns (saved?,
    problems, warnings)."""
    from .store import carry_over
    found = capture()
    problems, warnings = found["problems"], found["warnings"]
    if not found["windows"]:
        return False, problems + [tr("沒有讀到任何 Terminator 視窗，保留原本的存檔")], warnings
    if problems and not partial:
        return False, problems, warnings
    state = new_state(found["windows"])
    old, digest = store.load()
    if old:
        warnings += carry_over(old, state)
    if title:
        store.create(state, title)
    else:
        store.write(state, digest, noop("儲存現況"))
    return True, problems, warnings
