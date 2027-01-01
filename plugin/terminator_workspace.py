"""Terminator plugin: tell Terminator Workspace how the windows are laid out.

Listens on two private Unix sockets. Whoever connects to PID.sock gets one JSON
document and is disconnected; nothing is read from the client. PID.show takes
the process id of a shell and opens the tab it is in, or "window" and the number
of an X window and gives the keyboard to a terminal in it. That is all: the plugin
cannot be used to type, run or change anything in Terminator.
"""
import json
import os
import socket

from gi.repository import GLib, Gtk

from terminatorlib import plugin
from terminatorlib.factory import Factory
from terminatorlib.terminator import Terminator
from terminatorlib.util import err

AVAILABLE = ["TerminatorWorkspace"]
PROTOCOL = 1


def runtime_dir():
    return os.environ.get("TWS_RUNTIME_DIR") or os.path.join(
        os.environ.get("XDG_RUNTIME_DIR") or os.path.expanduser("~/.cache"),
        "terminator-workspace")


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


def xid(window):
    """The number of the X window; there is none on Wayland."""
    surface = window.get_window()
    return surface.get_xid() if hasattr(surface, "get_xid") else None


def show(data):
    """Open the tab of the terminal with this shell and focus the terminal."""
    if data.startswith(b"window ") and data[7:].isdigit():
        return focus(int(data[7:]))
    if not data.isdigit():
        return False
    terminator = Terminator()
    for terminal in terminator.terminals:
        # One hidden by a zoomed neighbour is in no window
        if terminal.pid == int(data) and terminal.get_toplevel() in terminator.windows:
            terminal.ensure_visible_and_focussed()
            return True
    return False


def focus(number):
    """Let a terminal of the window have the keyboard. After a click on the
    label of a tab the label has it, and whatever is typed is lost."""
    window = next((w for w in Terminator().windows if xid(w) == number), None)
    if not window:
        return False
    # Whoever is renaming a tab or searching wants to go on with that
    if window.get_focussed_terminal() or isinstance(window.get_focus(), Gtk.Entry):
        return True
    last, child = window.last_active_term, window.get_child()
    if Factory().type(child) == "Notebook":
        last = child.last_active_term.get(child.get_nth_page(child.get_current_page()))
    visible = list(window.get_visible_terminals())
    terminal = next((t for t in visible if last and t.uuid == last), visible[0] if visible else None)
    if terminal:
        terminal.grab_focus()
    return bool(terminal)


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
            "zoomed": bool(window.get_property("term_zoomed")),
            "xid": xid(window),
            "tabs": [t for t in tabs if t["layout"]]}


def describe():
    windows = [describe_window(w) for w in Terminator().windows]
    return {"protocol": PROTOCOL, "pid": os.getpid(),
            "windows": [w for w in windows if w["tabs"]]}


class TerminatorWorkspace(plugin.Plugin):
    capabilities = ["session"]

    def __init__(self):
        plugin.Plugin.__init__(self)
        self.opened = []  # (path, socket, GLib source)
        # Set to start Terminator through XWayland, not for what runs in it
        if os.environ.pop("TWS_X11", None):
            os.environ.pop("GDK_BACKEND", None)
        folder = runtime_dir()
        os.makedirs(folder, mode=0o700, exist_ok=True)
        os.chmod(folder, 0o700)
        self.listen(os.path.join(folder, "%d.sock" % os.getpid()), self.tell)
        self.listen(os.path.join(folder, "%d.show" % os.getpid()), self.show)

    def listen(self, path, answer):
        if os.path.lexists(path):
            os.unlink(path)
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(path)
        sock.listen(8)
        sock.setblocking(False)
        watch = GLib.io_add_watch(sock.fileno(), GLib.IO_IN, self.on_client, sock, answer)
        self.opened.append((path, sock, watch))

    def on_client(self, _fd, _condition, sock, answer):
        try:
            client, _ = sock.accept()
        except OSError:
            return True
        try:
            # This runs in Terminator's UI loop: never wait long for a client
            client.settimeout(0.5)
            client.sendall(answer(client))
        except OSError as ex:
            err("TerminatorWorkspace: %s" % ex)
        finally:
            client.close()
        return True

    def tell(self, _client):
        try:
            answer = describe()
        except Exception as ex:
            answer = {"protocol": PROTOCOL, "error": "%s: %s" % (type(ex).__name__, ex)}
        return json.dumps(answer).encode("utf-8")

    def show(self, client):
        try:
            return b"ok" if show(client.recv(32)) else b"no"
        except OSError:
            raise
        except Exception as ex:
            err("TerminatorWorkspace: %s" % ex)
            return b"no"

    def unload(self):
        # Terminator reloads every plugin whenever it opens a terminal
        for path, sock, watch in self.opened:
            GLib.source_remove(watch)
            sock.close()
            if os.path.lexists(path):
                os.unlink(path)
        self.opened = []
