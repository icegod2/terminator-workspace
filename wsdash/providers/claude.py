import glob
import json
import os
import re

from ..i18n import noop, tr
from . import Field, Provider, Status

UUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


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


def choices(ctx):
    from time import localtime, strftime
    infos = sorted(((ctx.data["claude"] or {}).get("transcripts") or {}).values(),
                   key=lambda i: -i["mtime"])
    return [({"session_id": i["session_id"], "cwd": i["cwd"]},
             f"{strftime('%m/%d %H:%M', localtime(i['mtime']))}  {i['title'] or tr('（未命名）')}"
             f"  —  {i['cwd']}") for i in infos if i["cwd"]]


class Claude(Provider):
    key = "claude"
    label = "Claude"
    icon = "✳"
    group = "main"
    fields = (Field("session_id", "Claude session", "session id", choices),
              Field("cwd", noop("對話目錄"), noop("claude --resume 必須在原本的目錄執行")))

    def collect(self, procs):
        return {"live": live_sessions(procs), "transcripts": transcripts()}

    def detect(self, term, ctx):
        found = [c for c in (ctx.data["claude"] or {}).get("live", [])
                 if c["tty"] == term["tty"] and c["session_id"] and c["cwd"]]
        if len(found) > 1:
            term["warnings"].append(tr("同一個終端機有多個 Claude session，未記錄"))
        return {"session_id": found[0]["session_id"], "cwd": found[0]["cwd"]} \
            if len(found) == 1 else None

    def name(self, data, ctx):
        found = ctx.data["claude"] or {"live": [], "transcripts": {}}
        for c in found["live"]:
            if c["session_id"] == data.get("session_id") and c["name"]:
                return c["name"]
        info = found["transcripts"].get(data.get("session_id"))
        return info["title"] if info else ""

    def title(self, data, ctx=None):
        name = self.name(data, ctx) if ctx else ""
        return f"{name or str(data.get('session_id', '?'))[:8]}"

    def status(self, data, ctx):
        found = ctx.data["claude"]
        if not found:
            return Status(tr("無法查詢"), "bad")
        for c in found["live"]:
            if c["session_id"] == data.get("session_id"):
                return {"busy": Status(tr("忙碌"), "busy"), "idle": Status(tr("閒置"), "ok")}.get(
                    c["status"], Status(tr("執行中 {}", c["status"]).strip(), "ok"))
        if data.get("session_id") not in found["transcripts"]:
            return Status(tr("對話檔不存在"), "bad")
        return Status(tr("未執行"))

    def validate(self, data):
        # The id ends up in a shell command
        if not isinstance(data.get("session_id"), str) or not UUID.fullmatch(data["session_id"]):
            return tr("session id 格式不正確")
        if not isinstance(data.get("cwd"), str) or not data["cwd"].startswith("/"):
            return tr("對話目錄必須是絕對路徑")
        return None

    def identity(self, data):
        return data.get("session_id")

    def launch(self, data, ctx):
        found = ctx.data["claude"]
        if not found:
            return None, tr("無法確認 Claude 狀態，只開啟 shell")
        # Two processes must never write to the same conversation
        if any(c["session_id"] == data["session_id"] for c in found["live"]):
            return None, tr("這個 Claude 對話已在別處開啟，只開啟 shell")
        if data["session_id"] not in found["transcripts"]:
            return None, tr("Claude 對話檔不存在，只開啟 shell")
        return f"claude --resume {data['session_id']}", None
