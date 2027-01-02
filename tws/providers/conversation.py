"""What programs have in common that talk with an AI and can be started again
in the middle of a conversation."""
import os
import re

from ..i18n import tr
from . import Provider, Status

UUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")


def open_files(pid):
    """Paths a process has open; none if it ended or is somebody else's."""
    found = []
    try:
        for fd in os.listdir(f"/proc/{pid}/fd"):
            try:
                found.append(os.readlink(f"/proc/{pid}/fd/{fd}"))
            except OSError:
                pass
    except OSError:
        pass
    return found


def choices(key):
    def offer(ctx):
        from time import localtime, strftime
        infos = sorted(((ctx.data[key] or {}).get("transcripts") or {}).values(),
                       key=lambda i: -i["mtime"])
        return [({"session_id": i["session_id"], "cwd": i["cwd"]},
                 f"{strftime('%m/%d %H:%M', localtime(i['mtime']))}  {i['title'] or tr('（未命名）')}"
                 f"  —  {i['cwd']}") for i in infos if i["cwd"]]
    return offer


class Conversation(Provider):
    """collect() returns {"live": [{"pid", "tty", "session_id", "cwd", "name",
    "status"}], "transcripts": {session id: {"session_id", "title", "cwd",
    "mtime"}}}: what runs now, and everything that can be resumed."""
    group = "main"

    def resume(self, session_id):
        """Shell command that goes on with a conversation."""
        raise NotImplementedError

    def detect(self, term, ctx):
        found = [c for c in (ctx.data[self.key] or {}).get("live", [])
                 if c["tty"] == term["tty"] and c["session_id"] and c["cwd"]]
        if len(found) > 1:
            term["warnings"].append(tr("同一個終端機有多個 {} 對話，未記錄", self.label))
        return {"session_id": found[0]["session_id"], "cwd": found[0]["cwd"]} \
            if len(found) == 1 else None

    def name(self, data, ctx):
        found = ctx.data[self.key] or {"live": [], "transcripts": {}}
        for c in found["live"]:
            if c["session_id"] == data.get("session_id") and c["name"]:
                return c["name"]
        info = found["transcripts"].get(data.get("session_id"))
        return info["title"] if info else ""

    def title(self, data, ctx=None):
        name = self.name(data, ctx) if ctx else ""
        return f"{name or str(data.get('session_id', '?'))[:8]}"

    def status(self, data, ctx):
        found = ctx.data[self.key]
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
        found = ctx.data[self.key]
        if not found:
            return None, tr("無法確認 {} 狀態，只開啟 shell", self.label)
        # Two processes must never write to the same conversation
        if any(c["session_id"] == data["session_id"] for c in found["live"]):
            return None, tr("這個 {} 對話已在別處開啟，只開啟 shell", self.label)
        if data["session_id"] not in found["transcripts"]:
            return None, tr("{} 對話檔不存在，只開啟 shell", self.label)
        return self.resume(data["session_id"]), None
