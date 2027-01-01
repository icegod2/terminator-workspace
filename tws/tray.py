"""The icon in the top bar, with a menu for what is needed most.

It is shown by the desktop, if it can do that: Ubuntu, KDE and others can,
GNOME on its own cannot. Without it the program works as if there were none.
"""
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from .i18n import tr  # noqa: E402

WATCHER = "org.kde.StatusNotifierWatcher"


def library():
    """The module that shows icons, or None if it is not installed."""
    for name in ("AyatanaAppIndicator3", "AppIndicator3"):
        try:
            gi.require_version(name, "0.1")
            return getattr(__import__("gi.repository", fromlist=[name]), name)
        except (ImportError, ValueError, AttributeError):
            continue
    return None


def watch(changed):
    """Call changed(whether the desktop shows icons), now and later."""
    def appeared(bus, *_):
        def told(bus, result):
            try:
                changed(bus.call_finish(result).unpack()[0])
            except GLib.Error:
                changed(False)
        bus.call(WATCHER, "/StatusNotifierWatcher", "org.freedesktop.DBus.Properties", "Get",
                 GLib.Variant("(ss)", (WATCHER, "IsStatusNotifierHostRegistered")), None,
                 Gio.DBusCallFlags.NONE, 2000, None, told)
    Gio.bus_watch_name(Gio.BusType.SESSION, WATCHER, Gio.BusNameWatcherFlags.NONE,
                       appeared, lambda *_: changed(False))


class Tray:
    def __init__(self, changed):
        """changed: called when the desktop starts or stops showing icons."""
        self.library, self.changed = library(), changed
        self.there, self.icon, self.shown = False, None, None
        if self.library:
            watch(self.on_watch)

    def on_watch(self, there):
        self.there = there
        self.changed()

    def update(self, on, entries):
        """Show the icon or not. entries: [(text, handler or None)], where
        None instead of an entry is a line; the first is the main one."""
        if not self.library or not (on or self.icon):
            return
        kinds = self.library
        if not self.icon:
            self.icon = kinds.Indicator.new("terminator-workspace", "utilities-terminal-symbolic",
                                            kinds.IndicatorCategory.APPLICATION_STATUS)
            self.icon.set_title("Terminator Workspace")
        # Only a changed menu is replaced, as it may be open
        texts = [e and (e[0], bool(e[1])) for e in entries]
        self.handlers = [e and e[1] for e in entries]
        if texts != self.shown:
            self.shown, menu = texts, Gtk.Menu()
            for i, entry in enumerate(entries):
                if entry:
                    item = Gtk.MenuItem(label=entry[0], sensitive=bool(entry[1]))
                    item.connect("activate", self.on_item, i)
                else:
                    item = Gtk.SeparatorMenuItem()
                menu.append(item)
            menu.show_all()
            self.icon.set_menu(menu)
            self.icon.set_secondary_activate_target(menu.get_children()[0])  # the middle button
        self.icon.set_status(kinds.IndicatorStatus.ACTIVE if on else kinds.IndicatorStatus.PASSIVE)

    def on_item(self, _item, number):
        # Not now: what it does may open a dialog, which must not hold up the menu
        handler = self.handlers[number]
        GLib.idle_add(lambda: handler() and False)


def missing(tray):
    """Why there is no icon, or an empty text."""
    if not tray.library:
        return tr("需要 gir1.2-ayatanaappindicator3-0.1（sudo apt install gir1.2-ayatanaappindicator3-0.1）")
    return "" if tray.there else tr("這個桌面不顯示頂端列圖示；GNOME 需要 AppIndicator 擴充功能")
