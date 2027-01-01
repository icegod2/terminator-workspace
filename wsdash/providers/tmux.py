import re
import subprocess

from .. import procs as P
from ..i18n import noop, tr
from . import Field, Provider, Status, validate_programs

NAME = re.compile(r"[^-=$@%\s:.][^:.\x00-\x1f\x7f]*")
LAYOUT = re.compile(r"[0-9a-f]{4},[0-9x,{}\[\]]+")


def run(*args):
    """Lines printed by tmux, or None when no server is running."""
    try:
        res = subprocess.run(["tmux", "-u", *args], capture_output=True, text=True,
                             errors="replace", timeout=3)
    except FileNotFoundError:
        return None
    if res.returncode:
        err = res.stderr.strip()
        if "no server running" in err or "error connecting" in err or "server exited" in err:
            return None
        raise RuntimeError(err or "tmux failed")
    return res.stdout.splitlines()


class Tmux(Provider):
    key = "tmux"
    label = "tmux"
    icon = "▣"
    fields = (Field("session", "tmux session", noop("留空表示不使用 tmux"),
                    lambda ctx: [({"session": s["name"]}, s["name"])
                                 for s in (ctx.data["tmux"] or {}).get("sessions", {}).values()]),)

    def collect(self, procs):
        sessions, clients = {}, {}
        # Names come last so that spaces in them cannot shift other fields
        for row in run("list-sessions", "-F", "#{session_id} #{session_name}") or []:
            sid, name = row.split(" ", 1)
            sessions[sid] = {"name": name, "windows": []}
        if sessions:
            for row in run("list-panes", "-a", "-F", "#{session_id} #{window_id} #{window_index} "
                           "#{window_active} #{pane_active} #{pane_pid} #{pane_tty} "
                           "#{automatic-rename} #{window_layout} #{window_name}") or []:
                sid, wid, index, current, active, pid, tty, auto, layout, name = row.split(" ", 9)
                if sid not in sessions:
                    continue
                windows = sessions[sid]["windows"]
                if not windows or windows[-1]["id"] != wid:
                    windows.append({"id": wid, "index": int(index), "layout": layout,
                                    # An automatic name only repeats the program
                                    "name": "" if auto in ("1", "on") else name,
                                    "active": current == "1", "panes": []})
                windows[-1]["panes"].append({"pid": int(pid), "tty": tty, "active": active == "1"})
            for row in run("list-clients", "-F", "#{client_tty} #{session_id}") or []:
                tty, _, sid = row.rpartition(" ")
                clients[tty] = sid
        return {"sessions": sessions, "clients": clients}

    def detect(self, term, ctx):
        found = ctx.data["tmux"]
        session = found and found["sessions"].get(found["clients"].get(term["tty"]))
        return self.record(session, term, ctx) if session else None

    def record(self, session, term, ctx):
        """What a session holds. `term` becomes the pane that it shows."""
        if not NAME.fullmatch(session["name"]):
            term["warnings"].append(tr("無法記錄名稱特殊的 tmux session「{}」", session["name"]))
            return None
        windows, shown = [], None
        for w in session["windows"]:
            panes = []
            for pane in w["panes"]:
                fg = P.foreground(ctx.procs, pane["pid"])
                pid = fg["pid"] if fg else pane["pid"]
                found = {"pid": pane["pid"], "tty": pane["tty"], "cwd": P.cwd(pid) or term["cwd"],
                         "foreground": P.cmdline(pid), "comm": fg["comm"] if fg else ""}
                if w["active"] and pane["active"]:
                    # From here on, "the terminal" is the pane it shows; its
                    # directory and programs are kept there and not repeated.
                    shown = found
                    panes.append({"active": True, "shown": True})
                    continue
                found.update(programs={}, warnings=term["warnings"])
                from . import PROVIDERS
                for p in PROVIDERS:
                    data = p.detect(found, ctx) if p is not self else None
                    if data:
                        found["programs"][p.key] = data
                panes.append({"active": pane["active"], "cwd": found["cwd"],
                              "programs": found["programs"]})
            windows.append({"index": w["index"], "name": w["name"], "active": w["active"],
                            "layout": w["layout"], "panes": panes})
        if not shown:  # the session changed while it was being read
            term["warnings"].append(tr("無法讀取 tmux session「{}」的內容", session["name"]))
            return None
        term.update(shown)
        return {"session": session["name"], "windows": windows}

    def title(self, data, ctx=None):
        windows = data.get("windows") or []
        panes = sum(len(w["panes"]) for w in windows)
        size = tr("（{} 個 window、{} 個窗格）", len(windows), panes) if panes > 1 else ""
        return f"{data.get('session', '?')}{size}"

    def validate_windows(self, windows):
        """The saved structure ends up in shell scripts, so trust nothing."""
        def text(value):
            return isinstance(value, str) and not any(ord(c) < 32 or ord(c) == 127 for c in value)
        try:
            shown = 0
            for w in windows:
                if not (isinstance(w["index"], int) and text(w["name"]) and w["panes"]
                        and LAYOUT.fullmatch(w["layout"])):
                    return tr("window 資料格式錯誤")
                for pane in w["panes"]:
                    if pane.get("shown"):
                        shown += 1
                        continue
                    if not text(pane["cwd"]) or not pane["cwd"].startswith("/"):
                        return tr("窗格目錄必須是絕對路徑")
                    error = validate_programs(pane["programs"])
                    if error:
                        return error
            return None if shown == 1 else tr("window 資料不完整")
        except (KeyError, TypeError, AttributeError):
            return tr("window 資料格式錯誤")

    def exists(self, data, ctx):
        return any(s["name"] == data.get("session")
                   for s in (ctx.data["tmux"] or {}).get("sessions", {}).values())

    def status(self, data, ctx):
        if "tmux" in ctx.errors:
            return Status(tr("無法查詢"), "bad")
        return Status(tr("執行中"), "ok") if self.exists(data, ctx) else Status(tr("未執行"))

    def validate(self, data):
        name = data.get("session")
        # tmux itself turns ':' and '.' into '_'; a leading '-', '=', '$', '@'
        # or '%' would be read as an option or a special target.
        if not isinstance(name, str) or not NAME.fullmatch(name):
            return tr("名稱不可含有「:」「.」，也不可用「- = $ @ %」或空白開頭")
        return self.validate_windows(data["windows"]) if "windows" in data else None

    def identity(self, data):
        return data.get("session")
