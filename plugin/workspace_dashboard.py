"""Terminator plugin: tell Workspace Dashboard how the windows are laid out.

Listens on a private Unix socket. Whoever connects gets one JSON document and
is disconnected; nothing is ever read from the client, so the plugin cannot be
used to change anything in Terminator.
"""
import json
import os
import socket

from gi.repository import GLib

from terminatorlib import plugin
from terminatorlib.factory import Factory
from terminatorlib.terminator import Terminator
from terminatorlib.util import err

AVAILABLE = ["WorkspaceDashboard"]
PROTOCOL = 1


def runtime_dir():
    return os.environ.get("WSDASH_RUNTIME_DIR") or os.path.join(
        os.environ.get("XDG_RUNTIME_DIR") or os.path.expanduser("~/.cache"),
        "workspace-dashboard")


def describe_node(widget):
    """The layout below a widget, or None if it holds no terminal."""
    kind = Factory().type(widget)
    if kind == "Terminal":
        return {"type": "Terminal", "pid": widget.pid, "cwd": widget.get_cwd(),
                "profile": widget.get_profile(),
                "title": widget.titlebar.get_custom_string() or ""}
    if kind in ("HPaned", "VPaned"):
        children = [describe_node(c) for c in widget.get_children()]
        return {"type": kind, "ratio": round(widget.ratio, 4),
                "children": [c for c in children if c]}
    return None


def describe_window(window):
    tabs, active = [], 0
    for child in window.get_children():
        if Factory().type(child) == "Notebook":
            active = child.get_current_page()
            for n in range(child.get_n_pages()):
                page = child.get_nth_page(n)
                label = child.get_tab_label(page)
                tabs.append({"name": label.get_custom_label() or "",
                             "auto_name": label.get_label() or "",
                             "layout": describe_node(page)})
        else:
            layout = describe_node(child)
            if layout:
                tabs.append({"name": "", "auto_name": "", "layout": layout})
    title = window.title
    # Terminator formats a missing title as the word None
    text = "" if title.text in (None, "None") else title.text
    # Saved layouts pin whatever title a window had, usually the path of the
    # shell. That is not a name somebody chose.
    chosen = title.forced and not text.startswith("/")
    return {"name": text if chosen else "",
            "auto_name": text, "size": list(window.get_size()),
            "position": list(window.get_position()),
            "maximised": bool(window.ismaximised), "active_tab": active,
            # While one terminal is zoomed its siblings are not in the tree
            "zoomed": bool(window.is_zoomed()),
            "tabs": [t for t in tabs if t["layout"]]}


def describe():
    windows = [describe_window(w) for w in Terminator().windows]
    return {"protocol": PROTOCOL, "pid": os.getpid(),
            "windows": [w for w in windows if w["tabs"]]}


class WorkspaceDashboard(plugin.Plugin):
    capabilities = ["session"]

    def __init__(self):
        plugin.Plugin.__init__(self)
        self.path = self.sock = self.watch = None
        folder = runtime_dir()
        os.makedirs(folder, mode=0o700, exist_ok=True)
        os.chmod(folder, 0o700)
        path = os.path.join(folder, "%d.sock" % os.getpid())
        if os.path.lexists(path):
            os.unlink(path)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.path = path
        self.sock.listen(8)
        self.sock.setblocking(False)
        self.watch = GLib.io_add_watch(self.sock.fileno(), GLib.IO_IN, self.on_client)

    def on_client(self, _fd, _condition):
        try:
            client, _ = self.sock.accept()
        except OSError:
            return True
        try:
            # This runs in Terminator's UI loop: never wait long for a client
            client.settimeout(0.5)
            try:
                answer = describe()
            except Exception as ex:
                answer = {"protocol": PROTOCOL, "error": "%s: %s" % (type(ex).__name__, ex)}
            client.sendall(json.dumps(answer).encode("utf-8"))
        except OSError as ex:
            err("WorkspaceDashboard: %s" % ex)
        finally:
            client.close()
        return True

    def unload(self):
        # Terminator reloads every plugin whenever it opens a terminal
        if self.watch:
            GLib.source_remove(self.watch)
        if self.sock:
            self.sock.close()
        if self.path and os.path.lexists(self.path):
            os.unlink(self.path)
        self.watch = self.sock = self.path = None
