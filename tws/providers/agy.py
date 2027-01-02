"""Antigravity CLI. Its files are an internal format: all may be absent."""
import json
import os
import re
import sqlite3
from urllib.parse import quote, unquote, urlsplit

from .. import procs as P
from ..i18n import noop
from . import Field
from .conversation import UUID, Conversation, choices, open_files

LOCK = re.compile(rf"/presence/({UUID.pattern})\.lock")
STATUS = {"IDLE": "idle", "BUSY": "busy", "RUNNING": "busy", "CANCELING": "busy"}


def data_dir():
    return os.path.expanduser("~/.gemini/antigravity-cli")


def summaries():
    """{session id: (title, directory, status)}; empty if it cannot be read."""
    path = os.path.join(data_dir(), "conversation_summaries.db")
    found = {}
    try:
        db = sqlite3.connect(f"file:{quote(path)}?mode=ro", uri=True, timeout=0.5)
        try:
            for sid, title, preview, places, status in db.execute(
                    "SELECT conversation_id, title, preview, workspace_uris, status "
                    "FROM conversation_summaries"):
                found[sid] = (" ".join(str(title or preview or "").split()), directory(places),
                              STATUS.get(str(status).rsplit("_", 1)[-1], ""))
        finally:
            db.close()
    except sqlite3.Error:
        pass  # only titles and the like; conversations are found without it
    return found


def directory(places):
    """The first local directory in a JSON list of file:// addresses."""
    try:
        for uri in json.loads(places or "[]"):
            parts = urlsplit(uri)
            if parts.scheme == "file":
                return unquote(parts.path)
    except (ValueError, TypeError, AttributeError):
        pass
    return ""


def transcripts(known):
    """{session id: info} of every conversation that can be resumed."""
    found = {}
    try:
        entries = list(os.scandir(os.path.join(data_dir(), "conversations")))
    except OSError:
        return found
    for entry in entries:
        sid, kind = os.path.splitext(entry.name)
        if kind not in (".db", ".pb") or not UUID.fullmatch(sid):
            continue
        try:
            mtime = entry.stat().st_mtime
        except OSError:
            continue
        title, cwd, _ = known.get(sid, ("", "", ""))
        found[sid] = {"session_id": sid, "title": title, "cwd": cwd, "mtime": mtime}
    return found


def opened(pid):
    """Ids of the conversations a process has open. It keeps a lock file open
    for each; the files stay behind, so that they exist means nothing."""
    found = (LOCK.search(path) for path in open_files(pid))
    return sorted({match[1] for match in found if match})


def live_sessions(procs, known):
    found = []
    for proc in procs.values():
        if proc["comm"] != "agy":
            continue
        # Without a lock nothing has been said yet; without a tty it is a server
        for sid in opened(proc["pid"]) or ([None] if proc["tty"] else []):
            title, _, status = known.get(sid, ("", "", ""))
            found.append({"pid": proc["pid"], "tty": proc["tty"], "session_id": sid,
                          "cwd": P.cwd(proc["pid"]), "name": title, "status": status})
    return found


class Agy(Conversation):
    key = "agy"
    label = "Agy"
    icon = "✦"
    fields = (Field("session_id", "Agy session", "session id", choices("agy")),
              Field("cwd", noop("對話目錄"), noop("接回對話時使用的工作目錄")))

    def collect(self, procs):
        known = summaries()
        return {"live": live_sessions(procs, known), "transcripts": transcripts(known)}

    def resume(self, session_id):
        return f"agy --conversation={session_id}"
