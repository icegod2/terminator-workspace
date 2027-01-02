"""Codex CLI. Its files are an internal format: all may be absent.

Codex either keeps its conversation open itself, which tells for certain which
one it is, or leaves that to one server in the background for all terminals
(the default since 0.180). That server does not tell which terminal a
conversation is for, and keeps those of closed terminals open as well. Then only
the directory can tell, and nothing is recorded if it fits more than one.
"""
import glob
import os
import re
import sqlite3
from urllib.parse import quote

from .. import procs as P
from ..i18n import noop, tr
from . import Field
from .conversation import UUID, Conversation, choices, open_files

LOCK = re.compile(rf"/thread-writer-locks/({UUID.pattern})\.lock$")
ROLLOUT = re.compile(rf"/rollout-[^/]*-({UUID.pattern})\.jsonl$")


def data_dir():
    return os.environ.get("CODEX_HOME") or os.path.expanduser("~/.codex")


def query(name, sql):
    """Rows from the newest NAME_<version>.sqlite; none if it cannot be read."""
    def version(path):
        number = path.rsplit("_", 1)[1][:-7]
        return int(number) if number.isdigit() else -1
    paths = glob.glob(os.path.join(glob.escape(data_dir()), name + "_*.sqlite"))
    if not paths:
        return []
    try:
        db = sqlite3.connect(f"file:{quote(max(paths, key=version))}?mode=ro", uri=True, timeout=0.5)
        try:
            return db.execute(sql).fetchall()
        finally:
            db.close()
    except sqlite3.Error:
        return []  # only titles and the like; conversations are found without it


def conversations():
    """({session id: info} of all that can be resumed, ids of those that are
    only a part of another one)"""
    names = dict(query("state", "SELECT id, name FROM threads WHERE name <> ''"))
    known = {row[0]: row[1:] for row in query("state", "SELECT id, title, cwd, source FROM threads")}
    found, parts = {}, {sid for sid, row in known.items() if "subagent" in str(row[2])}
    for path in glob.glob(os.path.join(glob.escape(data_dir()), "sessions", "**", "rollout-*.jsonl"),
                          recursive=True):
        match = ROLLOUT.search(path)
        if not match or match[1] in parts:
            continue
        try:
            mtime = os.stat(path).st_mtime
        except OSError:
            continue
        title, cwd, _ = known.get(match[1], ("", "", ""))
        # Without a name of its own, the title is the whole first message
        title = " ".join(str(names.get(match[1]) or title or "").split())
        found[match[1]] = {"session_id": match[1], "cwd": str(cwd or ""), "mtime": mtime,
                           "title": title if len(title) <= 80 else title[:79] + "…"}
    return found, parts


def started(proc):
    """When a process was started, in seconds since 1970."""
    with open("/proc/stat", encoding="ascii") as f:
        boot = next(int(line.split()[1]) for line in f if line.startswith("btime"))
    return boot + int(proc["start"]) / os.sysconf("SC_CLK_TCK")


def created(sid):
    """When a conversation was begun: its id is a UUID of version 7."""
    return int(sid.replace("-", "")[:12], 16) / 1000


def opened(pid):
    """Ids of the conversations a process has open, even if nothing was said."""
    found = (LOCK.search(path) or ROLLOUT.search(path) for path in open_files(pid))
    return {match[1] for match in found if match}


def live_sessions(procs, known, parts):
    turns = {row[0]: row[1:3] for row in query(
        "thread_history", "SELECT thread_id, status, started_at, MAX(rollout_ordinal) "
        "FROM thread_turns GROUP BY thread_id")}
    found = []

    def add(proc, sid, holder, unclear=False):
        status, at = turns.get(sid, ("", 0))
        if status == "inProgress":
            # One that was cut off keeps this status until the next turn
            status = "busy" if (at or 0) >= int(started(holder)) else "idle"
        elif status:
            status = "idle"
        info = known.get(sid, {})
        found.append({"pid": proc["pid"], "tty": proc["tty"], "session_id": sid,
                      "cwd": info.get("cwd") or P.cwd(proc["pid"]), "name": info.get("title", ""),
                      "status": status, "unclear": unclear})

    server, served, clients = None, set(), []
    for proc in procs.values():
        if proc["comm"] != "codex":
            continue
        own = opened(proc["pid"]) - parts
        if "app-server" in P.cmdline(proc["pid"]):
            server, served = proc, served | own
        elif own:
            # Nothing has been said in one that cannot be resumed
            for sid in sorted(own & set(known)) or [None]:
                add(proc, sid, proc)
        elif proc["tty"]:
            clients.append((proc, P.cwd(proc["pid"])))

    for proc, cwd in clients:
        here = [sid for sid in served if sid in known and known[sid]["cwd"] == cwd]
        # It may just as well show one in which nothing has been said
        silent = any(created(sid) >= started(proc) - 1 for sid in served - set(known))
        if len(here) == 1 and not silent and [c for _, c in clients].count(cwd) == 1:
            add(proc, here[0], server)
        else:
            add(proc, None, proc, bool(here))
    return found


class Codex(Conversation):
    key = "codex"
    label = "Codex"
    icon = "◆"
    fields = (Field("session_id", "Codex session", "session id", choices("codex")),
              Field("cwd", noop("對話目錄"), noop("接回對話時使用的工作目錄")))

    def collect(self, procs):
        known, parts = conversations()
        return {"live": live_sessions(procs, known, parts), "transcripts": known}

    def detect(self, term, ctx):
        if any(c.get("unclear") and c["tty"] == term["tty"]
               for c in (ctx.data[self.key] or {}).get("live", [])):
            term["warnings"].append(tr("無法確定開著哪個 Codex 對話，未記錄；原因與解法請見 README"))
        return super().detect(term, ctx)

    def resume(self, session_id):
        return f"codex resume {session_id}"
