import base64
import re
import shlex

from ..i18n import noop, tr
from . import Field, Provider

# Ends up on ssh's command line: must never look like an option
HOST = re.compile(r"(ssh://)?([A-Za-z0-9_][A-Za-z0-9_.+-]*@)?"
                  r"([A-Za-z0-9_][A-Za-z0-9_.-]*|\[?[0-9A-Fa-f]*(:[0-9A-Fa-f.]*){2,}\]?)(?P<port>:\d+)?")

LOCAL = "[ -r ~/.bashrc ] && . ~/.bashrc\n"
# What a login shell would read
REMOTE = """[ -r /etc/profile ] && . /etc/profile
if [ -r ~/.bash_profile ]; then . ~/.bash_profile
elif [ -r ~/.bash_login ]; then . ~/.bash_login
elif [ -r ~/.profile ]; then . ~/.profile
elif [ -r ~/.bashrc ]; then . ~/.bashrc; fi
"""


def say(text, color=33):
    return f"printf '\\033[1;{color}m%s\\033[0m\\n' {shlex.quote(text)}"


def startup(lines, head):
    """A bash startup file that runs the lines one by one and then leaves the
    user at the prompt of that same shell. The first failure ends it."""
    out = [head]
    for i, line in enumerate(lines):
        out.append(say(f"$ {line}"))
        rest = [say(tr("✗ 第 {} 個指令失敗，後面的沒有執行：", i + 1), 31)] if i + 1 < len(lines) else [
            say(tr("✗ 第 {} 個指令失敗", i + 1), 31)]
        rest += [say(f"    {x}", 31) for x in lines[i + 1:]]
        # eval: a syntax error must not take the other lines with it
        out.append(f"eval {shlex.quote(line)} || {{ {'; '.join(rest)}; return; }}")
    return "\n".join(out) + "\n"


def shell(content):
    return f"exec bash --rcfile <(printf %s {shlex.quote(content)}) -i"


def remote_shell(lines):
    """For any login shell at the other end. Base64 needs no quoting there."""
    data = base64.b64encode(startup(lines, REMOTE).encode()).decode()
    run = shlex.quote(f"exec bash --rcfile <(echo {data} | base64 -d) -i")
    sorry = shlex.quote(tr("wsdash: 遠端沒有 bash 或 base64，指令沒有執行"))
    return "sh -c " + shlex.quote(
        "if command -v bash >/dev/null && command -v base64 >/dev/null; then "
        f"exec bash -c {run}; fi; echo {sorry}; exec \"${{SHELL:-sh}}\"")


def ssh_host(argv):
    """The host of a plain `ssh [-p port] [-l user] host`, or None."""
    args, port, user, host = list(argv[1:]), None, None, None
    if argv[0].rsplit("/", 1)[-1] != "ssh":
        return None
    while args:
        arg = args.pop(0)
        if arg[:2] in ("-p", "-l"):
            value = arg[2:] or (args.pop(0) if args else "")
            if arg[1] == "p":
                port = value
            else:
                user = value
        elif arg.startswith("-") or host:
            return None
        else:
            host = arg
    if not host or (port or user) and (host.startswith("ssh://") or ":" in host) or user and "@" in host:
        return None
    host = f"{user}@{host}" if user else host
    return f"ssh://{host}:{port}" if port else host


class Command(Provider):
    """Anything else: command lines the user typed for this terminal, run one
    after the other, on another machine if a host is given."""
    key = "command"
    icon = "$"
    group = "main"
    fields = (Field("host", noop("SSH 主機"), noop("留空表示在本機執行，例如 user@server 或 ssh://user@server:2222")),
              Field("lines", noop("指令"), noop("例如 npm run dev；不會自己結束的指令請放最後"), many=True))

    @property
    def label(self):
        return tr("自訂指令")

    def modern(self, data):
        """Earlier versions stored a single `line`."""
        data = dict(data)
        if "line" in data:
            line = data.pop("line")
            data.setdefault("lines", [line])
        if not data.get("host"):
            data.pop("host", None)
        return data

    def parts(self, data):
        """(host or "", lines that are not blank)"""
        data = self.modern(data)
        return data.get("host", ""), [x for x in data.get("lines") or [] if x.strip()]

    def from_argv(self, argv):
        """Entry that starts a program again which was seen running."""
        host = ssh_host(argv)
        if host and not self.validate({"host": host}):
            return {"host": host, "lines": []}
        return {"lines": [shlex.join(argv)]}

    def title(self, data, ctx=None):
        host, lines = self.parts(data)
        text = (lines or [""])[0] + (tr("（共 {} 個指令）", len(lines)) if len(lines) > 1 else "")
        return tr("：").join(x for x in (f"ssh {host}" if host else "", text) if x)

    def describe(self, data, ctx=None):
        host, lines = self.parts(data)
        return " ".join(([f"ssh {host}"] if host else []) + [f"$ {x}" for x in lines])

    def validate(self, data):
        data = self.modern(data)
        host, lines = data.get("host", ""), data.get("lines", [])
        if not isinstance(host, str) or not isinstance(lines, list) or not all(
                isinstance(x, str) for x in lines):
            return tr("格式錯誤")
        if any(ord(c) < 32 or ord(c) == 127 for x in lines for c in x):
            return tr("每個指令只能有一行")
        if host:
            match = HOST.fullmatch(host)
            if not match:
                return tr("SSH 主機格式錯誤，請填 user@server、~/.ssh/config 裡的名稱或 ssh://user@server:埠")
            if match["port"] and not match[1]:
                return tr("要指定連接埠請寫成 ssh://{}", host)
        elif not any(x.strip() for x in lines):
            return tr("請輸入指令或 SSH 主機")
        return None

    def show(self, data):
        """For the preview of a restore; several lines if there are several."""
        host, lines = self.parts(data)
        if not host and len(lines) == 1:
            return lines[0]
        head = f"ssh {host}" + (tr("，在遠端依序執行") if lines else "") if host else tr("{} 個指令", len(lines))
        return "\n".join([head] + [f"{i}. {x}" for i, x in enumerate(lines, 1)])

    def launch(self, data, ctx):
        host, lines = self.parts(data)
        if not host:
            return shell(startup(lines, LOCAL)), None
        ssh = f"ssh -- {shlex.quote(host)}" if not lines else (
            f"ssh -t -- {shlex.quote(host)} {shlex.quote(remote_shell(lines))}")
        # Through the user's own shell, which may know about keys and agents
        return shell("\n".join([
            LOCAL, say(f"$ ssh {host}"), ssh,
            f"[ $? = 255 ] && {say(tr('✗ SSH 連線失敗或中斷'), 31)}",
            say(tr("已離開 {}，回到本機", host), 36), ""])), None
