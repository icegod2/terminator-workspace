import glob
import json
import os

from ..i18n import noop
from . import Field
from .conversation import UUID, Conversation, choices


def config_dir():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")


_cache = {}


def read_transcript(path, stat):
    """Title and directory of a conversation. Its messages are not kept."""
    cached = _cache.get(path)
    if cached and cached[0] == (stat.st_mtime_ns, stat.st_size):
        return cached[1]
    title = agent = cwd = ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                want_cwd = not cwd and '"cwd"' in line
                if not want_cwd and '"ai-title"' not in line and '"agent-name"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(rec, dict):
                    continue
                if rec.get("type") == "ai-title":
                    title = rec.get("aiTitle") or title
                elif rec.get("type") == "agent-name":
                    agent = rec.get("agentName") or agent
                elif want_cwd and isinstance(rec.get("cwd"), str):
                    cwd = rec["cwd"]
    except OSError:
        pass
    info = {"session_id": os.path.basename(path)[:-6], "title": str(agent or title),
            "cwd": cwd, "mtime": stat.st_mtime}
    _cache[path] = ((stat.st_mtime_ns, stat.st_size), info)
    return info


def transcripts():
    """{session id: info} of every conversation that can be resumed."""
    found = {}
    for path in glob.glob(os.path.join(glob.escape(config_dir()), "projects", "*", "*.jsonl")):
        if UUID.fullmatch(os.path.basename(path)[:-6]):
            try:
                info = read_transcript(path, os.stat(path))
            except OSError:
                continue
            found[info["session_id"]] = info
    return found


def live_sessions(procs):
    """Claude Code's own registry. An internal format: every field may be absent."""
    found = []
    for path in glob.glob(os.path.join(glob.escape(config_dir()), "sessions", "*.json")):
        try:
            with open(path, encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        proc = procs.get(rec.get("pid")) if isinstance(rec, dict) else None
        # A leftover file may name a pid that now belongs to something else
        if not proc or str(rec.get("procStart", proc["start"])) != proc["start"]:
            continue
        found.append({"pid": proc["pid"], "tty": proc["tty"], "session_id": rec.get("sessionId"),
                      "cwd": rec.get("cwd"), "name": rec.get("name") or "",
                      "status": rec.get("status") or ""})
    return found


class Claude(Conversation):
    key = "claude"
    label = "Claude"
    icon = "✳"
    fields = (Field("session_id", "Claude session", "session id", choices("claude")),
              Field("cwd", noop("對話目錄"), noop("claude --resume 必須在原本的目錄執行")))

    def collect(self, procs):
        return {"live": live_sessions(procs), "transcripts": transcripts()}

    def resume(self, session_id):
        return f"claude --resume {session_id}"
