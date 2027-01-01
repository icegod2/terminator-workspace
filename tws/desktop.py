"""Moves windows of other programs: the only place that touches the desktop.

The work mode puts the dashboard at the left edge of a monitor and a real
Terminator window beside it. Everything is asked of the window manager, which
may be slow or refuse, so nothing here relies on a request having worked.
"""
import ctypes

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib  # noqa: E402

from .i18n import tr  # noqa: E402

WIDTH = 420  # of the list, in the work mode
Wnck = X11 = None


def unavailable():
    """Why windows cannot be moved here, or an empty text if they can."""
    global Wnck, X11
    if Gdk.Display.get_default().__class__.__name__ != "X11Display":
        return tr("工作模式需要 X11 或 XWayland；請確認沒有設定 GDK_BACKEND=wayland，或在登入時選擇「Ubuntu on Xorg」")
    try:
        gi.require_version("Wnck", "3.0")
        gi.require_version("GdkX11", "3.0")
        from gi.repository import GdkX11, Wnck as module
    except (ImportError, ValueError):
        return tr("工作模式需要 gir1.2-wnck-3.0（sudo apt install gir1.2-wnck-3.0）")
    Wnck, X11 = module, GdkX11
    return ""


def present(window):
    """Show a window of our own in front. After a click in the top bar, which
    GTK does not know about, it would else be left behind the others."""
    shown = window.get_mapped()
    window.present()
    if Gdk.Display.get_default().__class__.__name__ != "X11Display":
        return
    gi.require_version("GdkX11", "3.0")
    from gi.repository import GdkX11

    def focus(*_):
        if not shown:
            window.disconnect(handler)
        surface = window.get_window()
        surface.focus(GdkX11.x11_get_server_time(surface))
        return False
    if shown:
        focus()
    else:  # the window manager gives it the keyboard only once it is there
        handler = window.connect("map-event", focus)


def halves(area, width=WIDTH):
    """Split (x, y, width, height) into the list and the place beside it."""
    x, y, w, h = area
    width = min(width, w // 2)
    return (x, y, width, h), (x + width, y, w - width, h)


def near(geometry, area):
    """Is a window still where it was put? A terminal may leave out part of a
    character at the right and at the bottom."""
    return all(abs(a - b) <= 4 for a, b in zip(geometry[:2], area[:2])) and \
        all(-4 <= b - a <= 40 for a, b in zip(geometry[2:], area[2:]))


def choose(place, candidates):
    """The X window of a place reported by capture(), or None if unsure.

    candidates: [(xid, pid, position and outer size, inner size)]. An older
    plugin does not tell the xid; then only one window may fit."""
    mine = [c for c in candidates if c[1] == place["terminator"]]
    if place.get("xid"):
        return next((c[0] for c in mine if c[0] == place["xid"]), None)
    if len(mine) > 1:
        mine = [c for c in mine if list(c[2][:2]) == list(place["position"])
                and list(c[3]) == list(place["size"])]
    return mine[0][0] if len(mine) == 1 else None


def wait(condition, then, tries=50):
    """Call then() once condition() holds, or after a second in any case."""
    left = [tries]

    def look():
        left[0] -= 1
        if condition() or not left[0]:
            then()
            return False
        return True
    if look():
        GLib.timeout_add(20, look)


class Desktop:
    def __init__(self, window):
        """window: the dashboard itself, already shown."""
        Wnck.set_client_type(Wnck.ClientType.PAGER)  # acts for the user
        self.window, self.screen = window, Wnck.Screen.get_default()
        self.before = {}  # xid -> how the window was before it was moved
        self.own = None  # the same for the dashboard
        self.list_area = self.work_area = None
        self.shown, self.turn = None, 0

    def windows(self):
        self.screen.force_update()
        return {w.get_xid(): w for w in self.screen.get_windows()}

    def find(self, place):
        return choose(place, [(xid, w.get_pid(), tuple(w.get_geometry()),
                               tuple(w.get_client_window_geometry())[2:])
                              for xid, w in self.windows().items()])

    def enter(self):
        """Make the dashboard a narrow list at the left of its monitor."""
        window = self.window
        monitor = window.get_display().get_monitor_at_window(window.get_window())
        r = monitor.get_workarea()
        mine, _ = halves((r.x, r.y, r.width, r.height))
        # Other windows are measured in pixels of the screen, GTK's are not
        scale = monitor.get_scale_factor()
        self.list_area, self.work_area = halves([v * scale for v in (r.x, r.y, r.width, r.height)],
                                                WIDTH * scale)
        maximised = window.is_maximized()

        def shrink():
            if self.list_area is None:
                return  # left again in the meantime
            self.own = (*window.get_position(), *window.get_size(), maximised)
            window.move(*mine[:2])
            window.resize(mine[2], mine[3] - window.get_titlebar().get_allocated_height())
        if maximised:
            window.unmaximize()
        wait(lambda: not window.is_maximized(), shrink)

    def bring(self, xid, done):
        """Put a window beside the list and give it the keyboard. done(error)
        is called with None, or with a text for the user."""
        w = self.windows().get(xid)
        if not w or not self.work_area:
            done(tr("找不到這個視窗，可能剛關閉"))
            return
        self.turn += 1
        turn = self.turn
        new = xid not in self.before
        kept = {"maximised": w.is_maximized(), "full": w.is_fullscreen(),
                "minimised": w.is_minimized(), "workspace": w.get_workspace(),
                "area": self.work_area}
        here = self.screen.get_active_workspace()
        if here and not w.is_on_workspace(here):
            w.move_to_workspace(here)
        if w.is_fullscreen():
            w.set_fullscreen(False)
        # One that fills half of the screen counts as maximised in one direction
        large = lambda: w.is_maximized_horizontally() or w.is_maximized_vertically() or w.is_fullscreen()
        if large():
            w.unmaximize()
        if w.is_minimized():
            w.unminimize(self.now())

        def place():
            if turn != self.turn or not self.work_area or xid not in self.windows():
                done(None)
                return
            if new:
                # Its size when it is not maximised is known only now
                self.before[xid] = dict(kept, geometry=tuple(w.get_geometry()))
            self.move(w, self.work_area)
            w.activate(self.now())
            self.shown = xid
            wait(lambda: near(tuple(w.get_geometry()), self.work_area or (0, 0, 0, 0)),
                 lambda: done(None))
        wait(lambda: not large(), place)

    def show(self, xid):
        """Go to a window where it is. Returns whether it is still there."""
        w = self.windows().get(xid)
        if not w:
            return False
        here = self.screen.get_active_workspace()
        if w.get_workspace() and here and not w.is_on_workspace(here):
            w.get_workspace().activate(self.now())
        w.activate(self.now())
        return True

    def move(self, w, area):
        m = Wnck.WindowMoveResizeMask
        # With any other gravity, GNOME adds the height of the title bar
        w.set_geometry(Wnck.WindowGravity.STATIC, m.X | m.Y | m.WIDTH | m.HEIGHT, *area)

    def now(self):
        return X11.x11_get_server_time(self.window.get_window())

    def in_place(self, w):
        return not (w.is_maximized() or w.is_minimized()) and \
            near(tuple(w.get_geometry()), self.work_area)

    def accompany(self):
        """Bring the window beside the list to the front as well, without
        giving it the keyboard."""
        w = self.work_area and self.windows().get(self.shown)
        if w and self.in_place(w):
            restack(self.shown)

    def leave(self, own=True):
        """Put everything back, except what the user has moved since."""
        self.turn += 1
        windows = self.windows()
        for xid, old in self.before.items():
            w = windows.get(xid)
            if not w or not self.in_place(w):
                continue
            self.move(w, old["geometry"])
            if old["maximised"]:
                w.maximize()
            if old["full"]:
                w.set_fullscreen(True)
            if old["workspace"] and not w.is_on_workspace(old["workspace"]):
                w.move_to_workspace(old["workspace"])
            if old["minimised"]:
                w.minimize()
        if own and self.own:
            x, y, width, height, maximised = self.own
            held = [0]

            def back():
                """Ask again until the size has held for a while: while the
                contents are laid out for the other mode, their size wins."""
                if self.window.get_mapped() and self.window.desktop is None:
                    right = tuple(self.window.get_size()) == (width, height)
                    held[0] = held[0] + 1 if right else 0
                    self.window.resize(width, height)
                    self.window.move(x, y)
                    return held[0] > 10
                return True

            def finish():
                if maximised and self.window.desktop is None:
                    self.window.maximize()
            GLib.timeout_add(20, lambda: wait(back, finish) and False)
        self.before, self.own, self.shown = {}, None, None
        self.list_area = self.work_area = None
        self.window.get_display().sync()  # the program may end right after this


class ClientMessage(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("window", ctypes.c_ulong), ("message", ctypes.c_ulong),
                ("format", ctypes.c_int), ("data", ctypes.c_long * 5), ("rest", ctypes.c_long * 24)]


def restack(xid):
    """Raise a window. Neither Wnck nor GDK can ask for this without also
    moving the keyboard focus, or the window manager ignores them."""
    x = ctypes.CDLL("libX11.so.6")
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XInternAtom.restype = x.XDefaultRootWindow.restype = ctypes.c_ulong
    display = ctypes.c_void_p(x.XOpenDisplay(Gdk.Display.get_default().get_name().encode()))
    if not display:
        return
    atom = x.XInternAtom(display, b"_NET_RESTACK_WINDOW", 0)
    client_message, pager, above = 33, 2, 0
    event = ClientMessage(client_message, 0, 1, display, xid, atom, 32,
                          (ctypes.c_long * 5)(pager, 0, above))
    substructure = (1 << 19) | (1 << 20)
    x.XSendEvent(display, ctypes.c_ulong(x.XDefaultRootWindow(display)), 0,
                 ctypes.c_long(substructure), ctypes.byref(event))
    x.XCloseDisplay(display)
