"""Facts about running processes, read from /proc."""
import os

TERMINATOR = ("terminator", "x-terminal-emulator")
SHELLS = ("sh", "bash", "dash", "zsh", "fish")


def tty_name(tty_nr):
    major = (tty_nr >> 8) & 0xFFF
    minor = (tty_nr & 0xFF) | ((tty_nr >> 12) & 0xFFF00)
    if 136 <= major <= 143:
        return f"/dev/pts/{(major - 136) * 256 + minor}"
    return None


def parse_stat(text):
    # The command name may contain spaces and parentheses: split at the last one
    head, tail = text.rsplit(")", 1)
    pid, comm = head.split("(", 1)
    f = tail.split()
    return {"pid": int(pid), "comm": comm, "ppid": int(f[1]), "pgrp": int(f[2]),
            "tty": tty_name(int(f[4])), "tpgid": int(f[5]), "start": f[19]}


def read_all():
    procs = {}
    for name in os.listdir("/proc"):
        if name.isdigit():
            try:
                with open(f"/proc/{name}/stat", encoding="utf-8", errors="replace") as f:
                    p = parse_stat(f.read())
                procs[p["pid"]] = p
            except (OSError, ValueError, IndexError):
                pass  # ended while we were looking
    return procs


def cmdline(pid):
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
    except OSError:
        return []


def cwd(pid):
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return None


def foreground(procs, shell_pid):
    """The process the user is interacting with on that shell's tty."""
    shell = procs.get(shell_pid)
    if not shell or not shell["tty"]:
        return None
    members = [p for p in procs.values()
               if p["pgrp"] == shell["tpgid"] and p["tty"] == shell["tty"]]
    if not members:
        return shell
    current = procs.get(shell["tpgid"])
    if current not in members:
        current = min(members, key=lambda p: p["pid"])
    # `bash script` shares its process group with what it runs: look through it
    while current["comm"] in SHELLS:
        inner = [p for p in members if p["ppid"] == current["pid"]]
        if len(inner) != 1:
            break
        current = inner[0]
    return current


def terminators(procs):
    """Pids of this user's Terminator instances."""
    found = []
    for p in procs.values():
        if p["comm"] not in TERMINATOR and not p["comm"].startswith("python"):
            continue
        try:
            if os.stat(f"/proc/{p['pid']}").st_uid != os.getuid():
                continue
        except OSError:
            continue
        if any(os.path.basename(a) in TERMINATOR for a in cmdline(p["pid"])[:2]):
            found.append(p["pid"])
    return sorted(found)
