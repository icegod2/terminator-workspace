"""GTK window: the saved workspace next to what is running now."""
import copy
import json
import os
import shlex
import signal
import sys
import threading
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import __version__, autosave, capture, desktop, i18n, procs, restore  # noqa: E402
from . import session, settings, store as S, theme, tray  # noqa: E402
from .i18n import noop, tr  # noqa: E402
from .providers import BY_KEY, CONVERSATIONS, PROVIDERS, Context, validate_programs  # noqa: E402

INTERVAL = 2.0
HIDDEN_INTERVAL = 5.0  # while only the icon in the top bar is shown
CELLS = 20  # resolution of the split drawing
EDGE = 60  # how near to an edge a drag scrolls


def label(text="", css=None, **props):
    props.setdefault("xalign", 0)
    w = Gtk.Label(label=text, **props)
    for name in (css or "").split():
        w.get_style_context().add_class(name)
    return w


def box(vertical=True, spacing=6, **props):
    return Gtk.Box(orientation=Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL,
                   spacing=spacing, **props)


def scrolled(child, **props):
    w = Gtk.ScrolledWindow(**props)
    w.add(child)
    return w


def clear(container):
    for child in container.get_children():
        child.destroy()


def short(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path == home or path.startswith(home + "/") else path


# Only within this program: what is dragged stays in LayoutView.dragged
DRAG = [Gtk.TargetEntry.new("application/x-tws-window", Gtk.TargetFlags.SAME_APP, 0)]


class Pane(Gtk.Button):
    """One terminal in the drawing."""

    def __init__(self, on_click, on_double=None, on_menu=None):
        super().__init__()
        self.double, self.editable = False, bool(on_double)
        self.get_style_context().add_class("pane")
        self.content = box(spacing=3, valign=Gtk.Align.CENTER)
        self.add(self.content)
        self.shown = None
        if on_click:
            def on_press(_pane, event):
                if on_menu and event.type == Gdk.EventType.BUTTON_PRESS and event.button == 3:
                    on_menu(event)
                    return True
                self.double = event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1
                return False

            def on_clicked(_pane):  # when the button is released again
                double, self.double = self.double, False
                (on_double if double and on_double else on_click)()
            self.connect("button-press-event", on_press)
            self.connect("clicked", on_clicked)
        else:
            self.set_can_focus(False)
            self.get_style_context().add_class("fixed")

    def show_term(self, term, ctx):
        rows = []  # kind, icon, text, status, level

        def add(key, data, where=""):
            provider = BY_KEY.get(key)
            if not provider:
                rows.append(("shell", "?", tr("{}{}（不支援的項目）", where, key), "", ""))
                return
            status = provider.status(data, ctx) if ctx else None
            rows.append((key, provider.icon, where + provider.title(data, ctx),
                         status.text if status else "", status.level if status else ""))

        programs = term["programs"]
        for key, data in programs.items():
            add(key, data)
        for w, n, inner in S.inner_panes(term):
            for key, data in inner["programs"].items():
                add(key, data, f"[{w['index']}.{n}] ")
        if not any(k in programs for k in CONVERSATIONS + ("command",)) and term.get("foreground"):
            rows.append(("shell", "❯", os.path.basename(term["foreground"][0]), "", ""))
        if not rows:
            rows.append(("shell", "❯", "shell", "", ""))
        missing = not os.path.isdir(term["cwd"])
        content = (rows, term["cwd"], missing)
        if content == self.shown:
            return
        self.shown = content
        kinds = CONVERSATIONS + ("command", "tmux", "shell")
        style = self.get_style_context()
        for kind in kinds:
            style.remove_class(kind)
        style.add_class(next(k for k in kinds if k in programs or k == "shell"))
        clear(self.content)
        for kind, icon, text, status, level in rows:
            line = box(False, 8)
            line.pack_start(label(icon, f"icon {kind}"), False, False, 0)
            line.pack_start(label(text, ellipsize=Pango.EllipsizeMode.END), False, True, 0)
            if status:
                line.pack_end(label(status, f"chip {level}", valign=Gtk.Align.CENTER), False, False, 0)
            self.content.add(line)
        self.content.add(label(short(term["cwd"]) + (tr("（目錄不存在）") if missing else ""),
                               "error" if missing else "path",
                               ellipsize=Pango.EllipsizeMode.MIDDLE))
        self.set_tooltip_text("\n".join(
            [f"{k}: " + (BY_KEY[k].describe(d) if k == "command" else
                         ", ".join(v for v in d.values() if isinstance(v, str)))
             for k, d in S.all_programs(term) if isinstance(d, dict)] + [term["cwd"]]
            + ([tr("雙擊可在小視窗編輯，右鍵可分割或刪除")] if self.editable else [])))
        self.show_all()


class LayoutView(Gtk.Box):
    """Windows, tabs and splits, drawn roughly to scale."""

    def __init__(self, empty_text, on_select=None, on_delete=None,
                 on_rename=None, on_add_tab=None, on_open=None,
                 on_delete_tab=None, on_split=None, on_delete_pane=None,
                 draggable=False):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14, border_width=12)
        self.set_vexpand(False)  # the panes inside ask for more; stay at the top
        self.empty_text, self.on_select, self.on_delete = empty_text, on_select, on_delete
        self.on_rename, self.on_add_tab, self.on_open = on_rename, on_add_tab, on_open
        self.on_delete_tab = on_delete_tab
        self.on_split, self.on_delete_pane, self.menu = on_split, on_delete_pane, None
        self.draggable, self.dragged = draggable, None  # (key, copy of the window, tab number or None)
        self.end_rename = lambda revert=False: None  # replaced while a name is typed
        self.signature, self.windows = None, []
        self.panes, self.notebooks, self.titles, self.tab_labels = [], [], [], []
        self.selected = None
        self.keys, self.opened, self.cards = [], set(), []  # folded unless opened
        self.fold_all = Gtk.Button(no_show_all=True)
        self.fold_all.set_relief(Gtk.ReliefStyle.NONE)
        self.fold_all.connect("clicked", self.on_fold_all)

    @staticmethod
    def shape(node):
        if node["type"] == "Terminal":
            return "T"
        return [node["type"], node["ratio"], [LayoutView.shape(c) for c in node["children"]]]

    def on_fold(self, number):
        self.toggle(self.keys[number])

    def toggle(self, key):
        if key in self.keys:
            self.opened ^= {key}
            self.show_folds()
        return False

    def double_click_time(self):
        return Gtk.Settings.get_default().get_property("gtk-double-click-time")

    def name_clicks(self, number, fold, title, entry):
        """Two clicks on the name rename the window, one folds it. Only the
        name has to wait for a second click; the rest of the bar does not."""
        state = {"on_name": False, "timer": 0}

        def on_press(_fold, event):
            if event.button != 1:
                return False
            start = title.get_allocation().x - fold.get_allocation().x
            state["on_name"] = start <= event.x < start + title.get_allocated_width()
            if state["on_name"] and event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS:
                state["on_name"] = False
                if state["timer"]:
                    GLib.source_remove(state["timer"])
                    state["timer"] = 0
                self.rename(self.windows[number], fold, entry)
                return True
            return False

        def on_click(_fold):
            key = self.keys[number]
            if not state["on_name"]:
                self.toggle(key)
            elif not state["timer"]:
                def later():
                    state["timer"] = 0
                    return self.toggle(key)
                state["timer"] = GLib.timeout_add(self.double_click_time(), later)
            state["on_name"] = False

        fold.connect("button-press-event", on_press)
        fold.connect("clicked", on_click)

    def on_fold_all(self, _button):
        self.opened = set() if self.opened else set(self.keys)
        self.show_folds()

    def show_folds(self):
        for key, (arrow, notebook, summary) in zip(self.keys, self.cards):
            folded = key not in self.opened
            arrow.set_text("▸" if folded else "▾")
            notebook.set_visible(not folded)
            summary.set_visible(folded)
        self.fold_all.set_visible(len(self.keys) > 1)
        self.fold_all.set_label(tr("全部收合") if self.opened else tr("全部展開"))

    def drag_from(self, widget, number, tab=None):
        """Let a window, or one tab of it, be dragged by a part of it."""
        widget.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, DRAG, Gdk.DragAction.COPY)
        widget.connect("drag-begin", self.on_drag_begin, number, tab)
        widget.connect("drag-data-get", lambda _w, _c, data, *_: data.set(data.get_target(), 8, b"1"))

    def on_drag_begin(self, _widget, context, number, tab):
        # What is running may change before the button is released
        self.dragged = self.keys[number], copy.deepcopy(self.windows[number]), tab
        window = self.windows[number]
        name = S.window_label(window) if tab is None else S.tab_label(window["tabs"][tab], tab)
        Gtk.drag_set_icon_widget(context, label(name, "heading drag-icon", visible=True), 0, 0)

    @staticmethod
    def summarize(summary, window, ctx):
        """What a folded window holds; busy conversations stay noticeable."""
        found = [(k, d) for _, _, _, t in S.all_terminals({"windows": [window]})
                 for k, d in S.all_programs(t) if k in BY_KEY]
        counts = [f"{len(window['tabs'])} tab"] + [
            f"{sum(k == p.key for k, _ in found)} {p.label}" for p in PROVIDERS
            if any(k == p.key for k, _ in found)]
        busy = sum(bool(s and s.level == "busy") for s in
                   (BY_KEY[k].status(d, ctx) for k, d in found if ctx))
        text, chip = summary.get_children()
        text.set_text(" · ".join(counts))
        chip.set_text(tr("{} 忙碌", busy))
        chip.set_visible(bool(busy))

    def update(self, windows, ctx, keys=None):
        """keys identify windows between updates, so that they stay open."""
        self.keys = list(keys) if keys is not None else [id(w) for w in windows]
        self.opened &= set(self.keys)
        self.windows = windows
        signature = json.dumps([[self.shape(t["layout"]) for t in w["tabs"]] for w in windows])
        if signature != self.signature:
            self.signature = signature
            self.rebuild(windows)
        for w, title in zip(windows, self.titles):
            auto = tr("（{}）", w["auto_name"]) if not w.get("name") and w.get("auto_name") else ""
            title.set_text(w.get("name") or tr("未命名視窗{}", auto))
        for w, (_, _, summary) in zip(windows, self.cards):
            self.summarize(summary, w, ctx)
        self.show_folds()
        tabs = [(i, t) for w in windows for i, t in enumerate(w["tabs"])]
        for (i, t), tab in zip(tabs, self.tab_labels):
            tab.set_text(S.tab_label(t, i))
        terms = [x[3] for x in S.all_terminals({"windows": windows})]
        for term, pane in zip(terms, self.panes):
            pane.show_term(term, ctx)

    def rename(self, target, shown, entry):
        """Type a name in place of the widget that shows it."""
        self.end_rename()
        before = target.get("name")

        def end(revert=False):
            self.end_rename = lambda revert=False: None
            for handler in handlers:
                entry.disconnect(handler)
            entry.hide()
            shown.show()
            if revert and target.get("name") != before:
                self.on_rename(target, before)

        def on_key(_entry, event):
            if event.keyval == Gdk.KEY_Escape:
                end(revert=True)
                return True
            return False

        entry.set_text(before or "")
        entry.set_placeholder_text(target.get("auto_name") or tr("未命名"))
        handlers = [entry.connect("changed", lambda e: self.on_rename(target, e.get_text())),
                    entry.connect("activate", lambda _e: end()),
                    entry.connect("key-press-event", on_key),
                    entry.connect("focus-out-event", lambda *_: end() or False)]
        self.end_rename = end
        shown.hide()
        entry.show()
        entry.grab_focus()

    def rename_tab(self, number, tab):
        self.rename(self.windows[number]["tabs"][tab], *self.tab_widgets[number][tab])

    def on_tab_press(self, _widget, event, number, tab):
        if event.type == Gdk.EventType.DOUBLE_BUTTON_PRESS and event.button == 1:
            GLib.idle_add(lambda: self.on_open(self.tab_pane(number, tab), True) and False)
            return True
        return False

    def tab_pane(self, number, tab):
        """Number of the pane to show for a tab: the selected one if it is in
        there, else one with a conversation, else the first."""
        wanted = self.windows[number]["tabs"][tab]
        found = [(i, x[3]) for i, x in enumerate(S.all_terminals({"windows": self.windows}))
                 if x[1] is wanted]
        if self.selected in [i for i, _ in found]:
            return self.selected
        return next((i for i, t in found if any(k in t["programs"] for k in CONVERSATIONS)),
                    found[0][0])

    def rebuild(self, windows):
        self.end_rename()
        pages = [n.get_current_page() for n in self.notebooks]
        clear(self)
        self.panes, self.notebooks, self.titles, self.tab_labels = [], [], [], []
        self.cards, self.tab_widgets = [], []
        if not windows:
            self.add(label(self.empty_text, "dim", wrap=True))
        for n, w in enumerate(windows):
            title = label("", "heading", ellipsize=Pango.EllipsizeMode.END)
            notebook = Gtk.Notebook(scrollable=True)
            self.titles.append(title)
            self.tab_widgets.append([])
            first = len(self.panes)
            for i, t in enumerate(w["tabs"]):
                text = label()
                self.tab_labels.append(text)
                tab = text
                if self.on_rename:
                    tab, shown = box(False, 0), Gtk.EventBox(visible_window=False)
                    shown.add(text)
                    shown.set_tooltip_text(tr("雙擊可在小視窗修改名稱和設定"))
                    shown.connect("button-press-event", self.on_tab_press, n, i)
                    entry = Gtk.Entry(no_show_all=True, width_chars=16, truncate_multiline=True)
                    tab.add(shown)
                    tab.add(entry)
                    close = Gtk.Button.new_from_icon_name("window-close-symbolic", Gtk.IconSize.MENU)
                    close.set_relief(Gtk.ReliefStyle.NONE)
                    close.set_focus_on_click(False)
                    close.set_tooltip_text(tr("從手動存檔刪除這個 tab（不會關閉執行中的 tab）"))
                    close.get_style_context().add_class("close-tab")
                    close.connect("clicked", lambda _b, n=n, i=i: self.on_delete_tab(n, i))
                    tab.add(close)
                    tab.show_all()
                    self.tab_widgets[-1].append((shown, entry))
                grid = self.draw(t["layout"])
                grid.set_border_width(6)
                grid.set_size_request(-1, 190)
                if self.draggable:
                    tab = Gtk.EventBox(visible_window=False)
                    tab.add(text)
                    tab.set_tooltip_text(tr("拖到左邊的某個視窗，可只加入這個 tab"))
                    tab.show_all()
                    self.drag_from(tab, n, i)
                notebook.append_page(grid, tab)
            if self.on_add_tab:
                button = Gtk.Button.new_from_icon_name("list-add-symbolic", Gtk.IconSize.BUTTON)
                button.set_relief(Gtk.ReliefStyle.NONE)
                button.set_tooltip_text(tr("在存檔的這個視窗新增 tab"))
                button.connect("clicked", lambda _b, n=n: self.on_add_tab(n))
                button.show_all()
                notebook.set_action_widget(button, Gtk.PackType.END)
            card, heading = box(spacing=0), box(False)
            card.get_style_context().add_class("card")
            card.set_vexpand(False)  # or it takes a share of the unused space
            heading.get_style_context().add_class("card-head")
            arrow, fold = label("▾", "arrow"), Gtk.Button(relief=Gtk.ReliefStyle.NONE)
            fold.set_tooltip_text(tr("收合或展開"))
            fold.get_style_context().add_class("fold")
            line, summary = box(False, 8), box(False, 8, no_show_all=True)
            summary.add(label("", "dim", visible=True))
            summary.add(label("", "chip busy", valign=Gtk.Align.CENTER))
            line.pack_start(arrow, False, False, 0)
            line.pack_start(title, False, True, 0)
            line.pack_end(summary, False, False, 0)
            fold.add(line)
            if not self.on_rename:
                fold.connect("clicked", lambda _b, n=n: self.on_fold(n))
            heading.pack_start(fold, True, True, 0)
            self.cards.append((arrow, notebook, summary))
            if self.draggable:
                fold.set_tooltip_text(tr("單擊可收合或展開，拖到左邊可加入手動存檔"))
                for part in [fold] + self.panes[first:]:
                    self.drag_from(part, n)
            if self.on_delete:
                button = Gtk.Button.new_from_icon_name("user-trash-symbolic", Gtk.IconSize.BUTTON)
                button.set_relief(Gtk.ReliefStyle.NONE)
                button.set_tooltip_text(tr("從手動存檔刪除這個視窗（不會關閉執行中的視窗）"))
                button.connect("clicked", lambda _b, n=n: self.on_delete(n))
                heading.pack_end(button, False, False, 0)
            if self.on_rename:
                entry = Gtk.Entry(no_show_all=True, truncate_multiline=True)
                heading.pack_start(entry, True, True, 0)
                self.name_clicks(n, fold, title, entry)
                fold.set_tooltip_text(tr("單擊可收合或展開，雙擊名稱可修改"))
                button = Gtk.Button.new_from_icon_name("document-edit-symbolic", Gtk.IconSize.BUTTON)
                button.set_relief(Gtk.ReliefStyle.NONE)
                button.set_tooltip_text(tr("修改視窗名稱"))
                button.connect("clicked", lambda _b, n=n, fold=fold, entry=entry:
                               self.rename(self.windows[n], fold, entry))
                heading.pack_end(button, False, False, 0)
            card.pack_start(heading, False, False, 0)
            card.pack_start(notebook, False, False, 0)
            self.pack_start(card, False, False, 0)
            notebook.show_all()
            if n < len(pages):
                notebook.set_current_page(pages[n])
            self.notebooks.append(notebook)
        self.show_all()
        self.select(self.selected if self.selected is not None
                    and self.selected < len(self.panes) else None)

    def show_menu(self, index, event):
        self.end_rename()
        self.on_select(index)
        window, tab, path, _ = list(S.all_terminals({"windows": self.windows}))[index]
        delete = tr("刪除這個窗格") if path else tr("刪除這個 tab") if len(window["tabs"]) > 1 else tr("刪除這個視窗")
        self.menu = Gtk.Menu(attach_widget=self)
        for text, action, *args in ((tr("編輯…"), self.on_open),
                                    (tr("左右分割"), self.on_split, "HPaned"),
                                    (tr("上下分割"), self.on_split, "VPaned"),
                                    (delete, self.on_delete_pane)):
            item = Gtk.MenuItem(label=text)
            # Not now: the pane may go away, and a dialog would keep the menu
            item.connect("activate", lambda _i, action=action, args=args:
                         GLib.idle_add(lambda: action(index, *args) and False))
            self.menu.append(item)
        self.menu.show_all()
        self.menu.popup_at_pointer(event)

    def draw(self, node):
        if node["type"] == "Terminal":
            index = len(self.panes)
            pane = Pane(self.on_select and (lambda: self.on_select(index)),
                        lambda: self.on_open(index), lambda event: self.show_menu(index, event))
            self.panes.append(pane)
            pane.set_hexpand(True)
            pane.set_vexpand(True)
            return pane
        grid = Gtk.Grid(row_homogeneous=True, column_homogeneous=True, hexpand=True, vexpand=True,
                        row_spacing=4, column_spacing=4)
        # Very narrow sides would be unreadable, so they are drawn wider
        first = round(min(max(node["ratio"], 0.2), 0.8) * CELLS)
        a, b = (self.draw(c) for c in node["children"])
        if node["type"] == "HPaned":
            grid.attach(a, 0, 0, first, 1)
            grid.attach(b, first, 0, CELLS - first, 1)
        else:
            grid.attach(a, 0, 0, 1, first)
            grid.attach(b, 0, first, 1, CELLS - first)
        return grid

    def card(self, number):
        return self.cards[number][1].get_parent()

    def window_at(self, widget, x, y):
        """Number of the window drawn at a place inside a widget, or None."""
        for n in range(len(self.cards)):
            card = self.card(n)
            where = widget.translate_coordinates(card, x, y)
            if where and 0 <= where[0] < card.get_allocated_width() \
                    and 0 <= where[1] < card.get_allocated_height():
                return n
        return None

    def mark(self, number):
        """Show which window would receive what is being dragged."""
        for n in range(len(self.cards)):
            style = self.card(n).get_style_context()
            (style.add_class if n == number else style.remove_class)("drop-target")

    def reveal(self, number):
        """Scroll to a window."""
        if number < len(self.cards):
            card = self.card(number)
            where = card.translate_coordinates(self, 0, 0)
            if where:
                self.get_ancestor(Gtk.ScrolledWindow).get_vadjustment().clamp_page(
                    where[1] - 12, where[1] + card.get_allocated_height() + 12)
        return False

    def select(self, index):
        self.selected = index
        for i, pane in enumerate(self.panes):
            style = pane.get_style_context()
            (style.add_class if i == index else style.remove_class)("selected")


class WorkList(Gtk.Box):
    """What is running, as a narrow list to pick from."""

    def __init__(self, on_window, on_pane, on_session):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8, border_width=8)
        self.on_window, self.on_pane, self.on_session = on_window, on_pane, on_session
        self.signature, self.opened = None, set()  # all others are folded
        # By key of the window, by shell or session name, by key of the window
        self.cards, self.panes, self.tab_labels = {}, {}, {}
        self.shown = None, None  # key and shell of what is beside the list
        self.fold_all = Gtk.Button(no_show_all=True, relief=Gtk.ReliefStyle.NONE, halign=Gtk.Align.END)
        self.fold_all.connect("clicked", self.on_fold_all)
        self.empty = label(tr("沒有執行中的 Terminator 視窗或 tmux session"), "dim", wrap=True, margin=12)

    def update(self, windows, keys, places, background, ctx):
        tabs = [[len(list(S.terminals(t["layout"]))) for t in w["tabs"]] for w in windows]
        sessions = [t["programs"]["tmux"]["session"] for t in background]
        # Titles change all the time; only their text is replaced, as a list
        # that is built again would miss a click that is under way
        signature = json.dumps([tabs, [p["shells"] for p in places], sessions])
        if signature != self.signature:
            self.signature = signature
            self.rebuild(tabs, keys, places, sessions)
        for key, w, place in zip(keys, windows, places):
            self.cards[key][2].get_child().set_text(S.window_label(w))
            for i, (t, name) in enumerate(zip(w["tabs"], self.tab_labels[key])):
                name.set_text(S.tab_label(t, i))
                name.set_visible(len(w["tabs"]) > 1 or bool(t.get("name")))
            terms = [x for t in w["tabs"] for _, x in S.terminals(t["layout"])]
            for term, shell in zip(terms, place["shells"]):
                self.panes[shell].show_term(term, ctx)
        for name, term in zip(sessions, background):
            self.panes[name].show_term(term, ctx)
        self.mark(*self.shown)

    def rebuild(self, tabs, keys, places, sessions):
        clear(self)
        self.cards, self.panes, self.tab_labels = {}, {}, {}
        for counts, key, place in zip(tabs, keys, places):
            content = self.card(key, "", lambda key=key: self.on_window(key))
            shells, self.tab_labels[key] = iter(place["shells"]), []
            for count in counts:
                name = label("", "work-tab", ellipsize=Pango.EllipsizeMode.END)
                self.tab_labels[key].append(name)
                content.add(name)
                for _ in range(count):
                    shell = next(shells)
                    self.add_pane(content, shell, lambda key=key, shell=shell: self.on_pane(key, shell))
        if sessions:
            content = self.card("background", tr("背景 tmux"), None)
            content.add(label(tr("沒有開在任何視窗裡，點選會開新視窗接上"), "path", wrap=True))
            for name in sessions:
                self.add_pane(content, name, lambda name=name: self.on_session(name))
        if not keys and not sessions:
            self.add(self.empty)
        self.show_all()
        for key in self.cards:
            self.show_fold(key)
        self.show_fold_all()

    def on_fold_all(self, _button):
        self.opened = set() if self.opened & set(self.cards) else set(self.cards)
        for key in self.cards:
            self.show_fold(key)

    def show_fold_all(self):
        self.fold_all.set_visible(len(self.cards) > 1)
        self.fold_all.set_label(tr("全部收合") if self.opened & set(self.cards) else tr("全部展開"))

    def add_pane(self, content, name, on_click):
        pane = self.panes[name] = Pane(on_click)
        content.add(pane)

    def card(self, key, name, on_click):
        card, head, content = box(spacing=0), box(False, 0), box(spacing=4, border_width=6)
        card.get_style_context().add_class("card")
        arrow = Gtk.Button(relief=Gtk.ReliefStyle.NONE, tooltip_text=tr("收合或展開"))
        arrow.add(label("▾", "arrow"))
        arrow.get_style_context().add_class("fold")

        def fold(*_):
            self.opened ^= {key}
            self.show_fold(key)
        arrow.connect("clicked", fold)
        title = Gtk.Button(relief=Gtk.ReliefStyle.NONE)
        title.add(label(name, "heading", ellipsize=Pango.EllipsizeMode.END))
        if on_click:
            title.set_tooltip_text(tr("把這個視窗放到右邊"))
        title.connect("clicked", lambda *_: on_click() if on_click else fold())
        head.pack_start(arrow, False, False, 0)
        head.pack_start(title, True, True, 0)
        card.add(head)
        card.add(content)
        self.add(card)
        self.cards[key] = card, arrow, title, content
        return content

    def show_fold(self, key):
        _, arrow, _, content = self.cards[key]
        arrow.get_child().set_text("▾" if key in self.opened else "▸")
        content.set_visible(key in self.opened)
        self.show_fold_all()

    def mark(self, key, shell=None):
        """Show which window, and which pane of it, is beside the list."""
        self.shown = key, shell
        for k, (card, *_) in self.cards.items():
            style = card.get_style_context()
            (style.add_class if k == key else style.remove_class)("current")
        for k, pane in self.panes.items():
            style = pane.get_style_context()
            (style.add_class if k == shell and shell is not None else style.remove_class)("selected")


class Chooser(Gtk.Dialog):
    """Pick one of many, with a search box."""

    def __init__(self, parent, title, options):
        super().__init__(title=title, transient_for=parent, modal=True,
                         default_width=760, default_height=440)
        self.add_buttons(tr("取消"), Gtk.ResponseType.CANCEL, tr("選擇"), Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)
        search = Gtk.SearchEntry(placeholder_text=tr("搜尋"))
        self.list = Gtk.ListBox()
        for value, text in options:
            row = Gtk.ListBoxRow()
            row.value, row.text = value, text.lower()
            row.add(label(text, ellipsize=Pango.EllipsizeMode.END, margin=6))
            self.list.add(row)
        self.list.set_placeholder(label(tr("沒有項目"), "dim", margin=12, visible=True))
        self.list.set_filter_func(lambda row: search.get_text().lower() in row.text)
        search.connect("search-changed", lambda *_: self.list.invalidate_filter())
        self.list.connect("row-activated", lambda *_: self.response(Gtk.ResponseType.OK))
        area = self.get_content_area()
        area.set_border_width(8)
        area.set_spacing(8)
        area.add(search)
        area.pack_start(scrolled(self.list), True, True, 0)
        self.show_all()

    def choose(self):
        ok = self.run() == Gtk.ResponseType.OK
        row = self.list.get_selected_row()
        self.destroy()
        return row.value if ok and row else None


class Editor(Gtk.Box):
    """Fields of the selected terminal; changes go straight into the state."""

    def __init__(self, window):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, border_width=10)
        self.window = window
        self.focus_line = None  # (field, number) to go to once drawn again
        self.show_target(None)

    def show_target(self, target):
        clear(self)
        self.target, self.names = target, {}
        if not target:
            return
        w, t, _, term = target
        self.term = term
        self.grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        self.row = 0
        self.names[id(w)] = self.entry(
            tr("視窗名稱"), w.get("name", ""), lambda v: w.update(name=v), w.get("auto_name") or tr("未命名"))
        hint = tr("未命名") if len(w["tabs"]) > 1 else tr("視窗只有一個 tab 時，Terminator 不會顯示 tab 名稱")
        self.names[id(t)] = self.entry(tr("Tab 名稱"), t.get("name", ""), lambda v: t.update(name=v), hint)
        self.entry(tr("目錄"), term["cwd"], lambda v: term.update(cwd=v))

        main = [p for p in PROVIDERS if p.group == "main"]
        for p in PROVIDERS:
            if p not in main:
                self.fields(p, optional=True)
        combo = Gtk.ComboBoxText(hexpand=False, halign=Gtk.Align.START)
        combo.append("", tr("只開 shell"))
        for p in main:
            combo.append(p.key, p.label)
        current = next((p.key for p in main if p.key in term["programs"]), "")
        combo.set_active_id(current)
        combo.connect("changed", self.on_program, main)
        self.attach(tr("還原時執行"), combo)
        if current:
            self.fields(BY_KEY[current])
        elif term.get("foreground"):
            line = shlex.join(term["foreground"])
            button = Gtk.Button(label=tr("使用儲存時執行的程式：{}", line[:80]), halign=Gtk.Align.START)
            button.connect("clicked", lambda *_: self.set_program(
                "command", BY_KEY["command"].from_argv(term["foreground"])))
            self.attach("", button)
        self.error = label("", "error", wrap=True)
        self.add(self.grid)
        self.add(self.error)
        self.show_all()
        self.focus_line = None
        self.check()

    def attach(self, text, *widgets):
        self.grid.attach(label(text, "dim", xalign=1), 0, self.row, 1, 1)
        for i, w in enumerate(widgets):
            self.grid.attach(w, i + 1, self.row, 1, 1)
        self.row += 1

    def entry(self, text, value, setter, hint="", *extra):
        entry = Gtk.Entry(text=str(value or ""), hexpand=True, placeholder_text=hint,
                          activates_default=True)

        def changed(e):
            setter(e.get_text())
            self.check()
            self.window.edited()
        entry.connect("changed", changed)
        self.attach(text, entry, *extra)
        return entry

    def fields(self, provider, optional=False):
        programs, key = self.term["programs"], provider.key
        # Emptying a field and typing again must not lose the rest of the entry
        # (for tmux: its windows and panes)
        kept = programs.get(key, {})

        def setter(field):
            def put(value):
                if optional and not value:
                    programs.pop(key, None)
                else:
                    data = programs.setdefault(key, kept)
                    new = provider.modern(dict(provider.modern(data), **{field.key: value}))
                    data.clear()
                    data.update(new)
            return put

        for field in provider.fields:
            if field.many:
                self.many(field, provider.modern(programs.get(key, {})).get(field.key), setter(field))
                continue
            extra = []
            if field.choices:
                button = Gtk.Button(label=tr("選擇…"))
                button.connect("clicked", self.on_choose, provider, field)
                extra.append(button)
            entry = self.entry(field.label, programs.get(key, {}).get(field.key, ""),
                               setter(field), field.hint, *extra)
            if key in CONVERSATIONS and field.key == "session_id":
                copy_button = Gtk.Button(label=tr("複製"))
                copy_button.connect("clicked", lambda _b, e=entry: Gtk.Clipboard.get(
                    Gdk.SELECTION_CLIPBOARD).set_text(e.get_text(), -1))
                self.grid.attach(copy_button, 3, self.row - 1, 1, 1)

    def many(self, field, values, put):
        """One row per value; they can be added, removed and moved."""
        values = list(values or [""])

        def redraw(focus):
            put(list(values))
            self.window.edited()
            self.focus_line = (field.key, focus)
            # Not now: this runs inside a signal of a widget being replaced
            target = self.target
            GLib.idle_add(lambda: self.target is target and self.show_target(target) and False)

        def insert(i):
            values.insert(i, "")
            redraw(i)

        def remove(i):
            del values[i]
            redraw(max(i - 1, 0))

        def move(i, to):
            values.insert(to, values.pop(i))
            redraw(to)

        def button(icon, tip, on, handler, *args):
            b = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
            b.set_tooltip_text(tip)
            b.set_sensitive(on)
            b.connect("clicked", lambda _b: handler(*args))
            return b

        for i, value in enumerate(values):
            def setter(text, i=i):
                values[i] = text
                put(list(values))
            tools = box(False, 0)
            last = len(values) - 1
            for b in (button("go-up-symbolic", tr("往前移"), i > 0, move, i, i - 1),
                      button("go-down-symbolic", tr("往後移"), i < last, move, i, i + 1),
                      button("window-close-symbolic", tr("刪除這個指令"), last > 0, remove, i)):
                tools.add(b)
            entry = self.entry(f"{field.label} {i + 1}", value, setter, field.hint, tools)
            entry.set_activates_default(False)
            entry.connect("activate", lambda _e, i=i: insert(i + 1))
            if self.focus_line == (field.key, i):
                GLib.idle_add(lambda e=entry: e.get_realized() and e.grab_focus() and False)
        add = Gtk.Button(label=tr("＋ 新增{}", field.label), halign=Gtk.Align.START)
        add.connect("clicked", lambda _b: insert(len(values)))
        self.attach("", add)

    def on_choose(self, _button, provider, field):
        ctx = self.window.ctx
        if not ctx:
            return
        value = Chooser(self.window, tr("選擇 {}", field.label), field.choices(ctx)).choose()
        if value:
            self.set_program(provider.key, value)

    def on_program(self, combo, main):
        key = combo.get_active_id()
        self.set_program(key, {f.key: f.empty() for f in BY_KEY[key].fields} if key else None, main)

    def set_program(self, key, data, replace=None):
        programs = self.term["programs"]
        group = BY_KEY[key].group if key else "main"
        for p in PROVIDERS:
            if group and p.group == group:
                programs.pop(p.key, None)
        if key:
            programs[key] = data
        self.window.edited()
        # Not now: this may be running inside a signal of a widget being replaced
        target = self.target
        GLib.idle_add(lambda: self.show_target(target) and False)

    def check(self):
        error = validate_programs(self.term["programs"])
        if not self.term["cwd"].startswith("/"):
            error = tr("目錄必須是絕對路徑")
        self.error.set_text(error or "")


class SettingsDialog(Gtk.Dialog):
    """The editor in a window of its own, working on a copy until saved."""

    def __init__(self, parent, window, tab, pane, name_first=False):
        super().__init__(title=tr("設定：{} / {}", S.window_label(window), S.tab_label(window["tabs"][tab], tab)),
                         transient_for=parent, modal=True, default_width=860, default_height=560)
        self.parent_window, self.original = parent, window
        self.copy = copy.deepcopy(window)
        self.add_button(tr("取消"), Gtk.ResponseType.CANCEL)
        self.save = self.add_button(tr("儲存"), Gtk.ResponseType.OK)
        self.save.get_style_context().add_class("suggested-action")
        self.set_default_response(Gtk.ResponseType.OK)
        area = self.get_content_area()
        area.set_border_width(8)
        area.set_spacing(8)
        t = self.copy["tabs"][tab]
        self.targets = [(self.copy, t, path, term) for path, term in S.terminals(t["layout"])]
        if len(self.targets) > 1:
            self.combo = Gtk.ComboBoxText()
            for i, (_, _, _, term) in enumerate(self.targets):
                text = S.describe(term, parent.ctx)
                self.combo.append_text(tr("窗格 {}：{}", i + 1, text if len(text) <= 70 else text[:69] + "…"))
            self.combo.set_active(pane)
            self.combo.connect("changed", lambda c: self.editor.show_target(self.targets[c.get_active()]))
            area.add(self.combo)
        self.editor = Editor(self)
        scroller = scrolled(self.editor)
        self.editor.set_focus_vadjustment(scroller.get_vadjustment())
        area.pack_start(scroller, True, True, 0)
        if parent.dirty:
            area.add(label(tr("其他還沒套用的編輯也會一起寫入存檔。"), "dim"))
        self.editor.show_target(self.targets[pane])
        self.edited()
        self.show_all()
        if name_first:
            self.editor.names[id(t)].grab_focus()

    @property
    def ctx(self):
        return self.parent_window.ctx

    @property
    def changed(self):
        return self.copy != self.original

    def edited(self):
        try:
            S.validate({"version": 1, "windows": [self.copy]})
            error = None
        except S.Invalid as e:  # maybe in a pane that is not shown now
            error = str(e)
        self.save.set_sensitive(not error)
        self.save.set_tooltip_text(error)


class RestoreDialog(Gtk.Dialog):
    def __init__(self, parent, sources, ctx, key="manual"):
        super().__init__(title=tr("還原工作區"), transient_for=parent, modal=True,
                         default_width=780, default_height=520)
        self.sources, self.ctx = {k: s for k, _, s in sources}, ctx
        self.clicked = None  # (timer, check button) until a second click is ruled out
        self.add_buttons(tr("取消"), Gtk.ResponseType.CANCEL, tr("開啟選取的視窗"), Gtk.ResponseType.OK)
        area = self.get_content_area()
        area.set_border_width(10)
        area.set_spacing(8)
        area.add(label(tr("會開啟新的 Terminator 視窗，不會關閉現有視窗。"), wrap=True))
        self.combo = Gtk.ComboBoxText()
        for k, text, _ in sources:
            self.combo.append(k, text)
        area.add(self.combo)
        tools = box(False, 8)
        self.all, self.none = Gtk.Button(label=tr("全選")), Gtk.Button(label=tr("全消"))
        self.all.connect("clicked", lambda *_: self.choose(True))
        self.none.connect("clicked", lambda *_: self.choose(False))
        self.count = label("", "dim")
        for w in (self.all, self.none, self.count):
            tools.pack_start(w, False, False, 0)
        tools.pack_end(label(tr("點一下選取，點兩下展開細目"), "dim"), False, False, 0)
        area.add(tools)
        self.content = box(spacing=10, border_width=6)
        area.pack_start(scrolled(self.content), True, True, 0)
        self.combo.connect("changed", lambda *_: self.fill())
        self.combo.set_active_id(key if key in self.sources else sources[0][0])
        self.show_all()

    @property
    def state(self):
        return self.sources[self.combo.get_active_id()]

    def fill(self):
        self.settle_click()
        clear(self.content)
        self.checks, self.heads, self.details = [], [], []
        for w in restore.plan(self.state, self.ctx):
            self.add_window(w)
        self.content.show_all()
        self.on_toggle()

    def add_window(self, w):
        """One line to tick; what it will do is folded away below it."""
        card, line = box(spacing=0), box(False, 4)
        card.get_style_context().add_class("card")
        check = Gtk.CheckButton(active=True, margin_start=8, tooltip_text=tr("還原這個視窗"))
        check.connect("toggled", self.on_toggle)
        arrow = Gtk.Button(relief=Gtk.ReliefStyle.NONE, tooltip_text=tr("展開或收合細目"))
        arrow.get_style_context().add_class("fold")
        arrow.add(label("▸", "arrow"))
        steps = [step for t in w["tabs"] for step in t["terminals"]]
        line.pack_start(check, False, False, 0)
        line.pack_start(arrow, False, False, 0)
        line.pack_start(label(w["label"], "heading", ellipsize=Pango.EllipsizeMode.END), False, True, 0)
        line.pack_end(label(tr("{} tab · {} 窗格", len(w["tabs"]), len(steps)), "dim", margin_end=10),
                      False, False, 0)
        notes = sum(len(step["notes"]) for step in steps)
        if notes:  # must not go unnoticed while it is folded
            line.pack_end(label(f"⚠ {notes}", "error", margin_end=6), False, False, 0)
        head = Gtk.EventBox()
        head.add(line)
        card.add(head)
        details = box(spacing=8, margin_start=40, margin_end=10, margin_bottom=10)
        for t in w["tabs"]:
            details.add(label(t["label"], "work-tab"))
            for step in t["terminals"]:
                details.add(label(f"{restore.action(step)}\n{short(step['cwd'])}",
                                  wrap=True, margin_start=16, selectable=True,
                                  wrap_mode=Pango.WrapMode.WORD_CHAR))
                for note in step["notes"]:
                    details.add(label(f"⚠ {note}", "error", wrap=True, margin_start=16))
        details.show_all()
        details.set_no_show_all(True)
        details.hide()
        card.add(details)

        def fold(*_):
            details.set_visible(not details.get_visible())
            arrow.get_child().set_text("▾" if details.get_visible() else "▸")

        def on_press(_head, event):
            # Counted here: GDK takes two double clicks in a row for a triple one
            if event.type != Gdk.EventType.BUTTON_PRESS or event.button != 1:
                return False
            if self.clicked and self.clicked[1] is check:
                GLib.source_remove(self.clicked[0])
                self.clicked = None
                fold()
            else:
                self.settle_click()
                limit = Gtk.Settings.get_default().get_property("gtk-double-click-time")
                self.clicked = GLib.timeout_add(limit, self.settle_click), check
            return False
        arrow.connect("clicked", fold)
        head.connect("button-press-event", on_press)
        self.content.add(card)
        self.checks.append(check)
        self.heads.append(head)
        self.details.append(details)

    def settle_click(self):
        """Tick the window that was clicked, now that it is no double click."""
        if self.clicked:
            (timer, check), self.clicked = self.clicked, None
            GLib.source_remove(timer)
            check.set_active(not check.get_active())
        return False

    def choose(self, on):
        self.settle_click()
        for check in self.checks:
            check.set_active(on)

    def selected(self):
        self.settle_click()
        return {i for i, c in enumerate(self.checks) if c.get_active()}

    def on_toggle(self, *_):
        number = sum(c.get_active() for c in self.checks)
        self.count.set_text(tr("已選 {} / {} 個視窗", number, len(self.checks)))
        self.all.set_sensitive(number < len(self.checks))
        self.none.set_sensitive(number > 0)
        self.set_response_sensitive(Gtk.ResponseType.OK, number > 0)


class PreferencesDialog(Gtk.Dialog):
    """Language, colors and about. Everything is used and stored at once; a
    new language closes the dialog, as the window has to be made again."""

    def __init__(self, parent):
        super().__init__(title=tr("設定"), transient_for=parent, modal=True, default_width=440)
        self.add_buttons(tr("關閉"), Gtk.ResponseType.CLOSE)
        area = self.get_content_area()
        area.set_border_width(14)
        area.set_spacing(10)
        self.error = label("", "error", wrap=True, no_show_all=True)

        area.add(label(tr("語言"), "column"))
        row, self.languages = box(False, 8), {}
        for key, name in i18n.LANGUAGES.items():
            b = self.option(self.languages, key, name, i18n.current)
            b.connect("toggled", self.on_choose, "language", key)
            row.pack_start(b, False, False, 0)
        area.add(row)

        area.add(label(tr("配色"), "column", margin_top=8))
        self.themes = {}
        for key, (name, colors) in theme.THEMES.items():
            b = self.option(self.themes, key, "", theme.current)
            b.get_style_context().add_class("theme")
            b.remove(b.get_child())
            line = box(False, 10)
            line.pack_start(label(name), False, False, 0)
            sample = Gtk.Label()
            sample.set_markup(f'<span background="{colors["bg"]}"> ' + " ".join(
                f'<span foreground="{colors[c]}">{text}</span>' for c, text in (
                    ("main", "$ tmux"), ("text", "~/app"), ("dim", "main"), ("accent", "✳ busy"))) + " </span>")
            line.pack_end(sample, False, False, 0)
            b.add(line)
            b.connect("toggled", self.on_choose, "theme", key)
            area.add(b)

        area.add(label(tr("頂端列"), "column", margin_top=8))
        why = tray.missing(parent.get_application().tray)
        self.tray = Gtk.CheckButton(label=tr("在頂端列顯示圖示；關閉視窗後繼續執行"),
                                    active=settings.values["tray"], sensitive=not why, tooltip_text=why or None)
        self.tray.connect("toggled", self.on_tray)
        area.add(self.tray)

        area.add(label(tr("關於"), "column", margin_top=8))
        area.add(label("Terminator Workspace", "heading"))
        area.add(label(tr("版本 {}", __version__), selectable=True, can_focus=False))
        area.add(label(tr("快速切換、儲存與還原 Terminator 工作區"), "dim about", wrap=True))
        area.add(self.error)
        self.show_all()

    @staticmethod
    def option(others, key, text, current):
        b = Gtk.RadioButton(label=text, draw_indicator=False, group=next(iter(others.values()), None))
        others[key] = b
        b.set_active(key == current)
        return b

    def on_choose(self, button, what, key):
        if not button.get_active() or settings.values[what] == key:
            return
        self.change(what, key)
        if what == "theme":
            self.get_transient_for().get_application().paint()
        else:
            self.response(Gtk.ResponseType.CLOSE)

    def on_tray(self, button):
        self.change("tray", button.get_active())
        self.get_transient_for().get_application().show_tray()

    def change(self, what, value):
        try:
            settings.change(what, value)
        except OSError as e:
            self.error.set_text(tr("設定沒有存下來：{}", e))
            self.error.show()


class SaveDialog(Gtk.Dialog):
    """Asks for the name of a save."""

    def __init__(self, parent, heading, button, title, shown=None):
        """shown: title of the save that could be replaced instead."""
        super().__init__(title=heading, transient_for=parent, modal=True, default_width=460)
        self.add_buttons(tr("取消"), Gtk.ResponseType.CANCEL, button, Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)
        self.store, self.same = parent.store, title if button == tr("修改") else None
        area = self.get_content_area()
        area.set_border_width(12)
        area.set_spacing(8)
        self.entry = Gtk.Entry(text=title, activates_default=True, placeholder_text=tr("存檔名稱"), max_length=80)
        self.error = label("", "error", wrap=True)
        self.replace = None
        if shown is not None:
            self.new = Gtk.RadioButton(label=tr("存成新的一份，名稱："))
            area.add(self.new)
            self.entry.set_margin_start(26)
            self.error.set_margin_start(26)
        else:
            area.add(label(tr("名稱：")))
        area.add(self.entry)
        area.add(self.error)
        if shown is not None:
            self.replace = Gtk.RadioButton(label=tr("取代目前顯示的「{}」", shown), group=self.new)
            area.add(self.replace)
            area.add(label(tr("原本的內容會留一份快照。"), "dim", margin_start=26))
            self.replace.connect("toggled", self.check)
        self.entry.connect("changed", self.check)
        self.show_all()
        self.check()
        self.entry.grab_focus()

    def title(self):
        return self.entry.get_text().strip()

    def replaces(self):
        return bool(self.replace and self.replace.get_active())

    def check(self, *_):
        title, error = self.title(), ""
        if not title:
            error = tr("請輸入名稱")
        elif title != self.same and self.store.find(title):
            error = tr("已經有同名的存檔")
        self.entry.set_sensitive(not self.replaces())
        self.error.set_text("" if self.replaces() else error)
        self.set_response_sensitive(Gtk.ResponseType.OK, self.replaces() or not error)


class SnapshotDialog(Gtk.Dialog):
    RESTORE, ADD = 1, 2

    def __init__(self, parent, store, current):
        super().__init__(title=tr("快照管理"), transient_for=parent, modal=True,
                         default_width=860, default_height=520)
        self.store, self.current = store, current
        self.add_buttons(tr("關閉"), Gtk.ResponseType.CLOSE, tr("取代目前的存檔"), self.RESTORE,
                         tr("加為新的手動存檔"), self.ADD)
        area = self.get_content_area()
        area.set_border_width(10)
        area.set_spacing(8)
        top = box(False)
        self.name = Gtk.Entry(hexpand=True, placeholder_text=tr("快照名稱"))
        create = Gtk.Button(label=tr("為目前存檔建立快照"))
        create.connect("clicked", self.on_create)
        self.rename = Gtk.Button(label=tr("為選取的快照命名"))
        self.rename.connect("clicked", self.on_rename)
        for w in (self.name, create, self.rename):
            top.add(w)
        area.add(top)
        self.list = Gtk.ListBox()
        self.list.set_placeholder(label(tr("還沒有快照"), "dim", margin=12, visible=True))
        self.list.connect("row-selected", self.on_select)
        self.diff = Gtk.TextView(editable=False, monospace=True, left_margin=8, top_margin=8)
        buffer = self.diff.get_buffer()
        buffer.create_tag("add", foreground=theme.colors()["main"])
        buffer.create_tag("del", foreground=theme.colors()["red"])
        paned = Gtk.Paned(position=300)
        paned.add1(scrolled(self.list))
        paned.add2(scrolled(self.diff))
        area.pack_start(paned, True, True, 0)
        self.fill()
        self.show_all()

    def fill(self):
        clear(self.list)
        for snap in self.store.snapshots():
            row = Gtk.ListBoxRow()
            row.snap = snap
            content = box(spacing=0, border_width=6)
            when = str(snap.get("created", ""))[:19].replace("T", " ")
            content.add(label(snap.get("name") or tr(snap.get("reason") or "快照"),
                              "heading" if snap.get("name") else None,
                              ellipsize=Pango.EllipsizeMode.END))
            kind = {"auto": tr("自動　"), "reboot": tr("自動　")}.get(snap.get("kind")) or \
                (tr("「{}」", snap["state"]["title"]) if snap["state"].get("title") else "")
            content.add(label(tr("{}{}　{} 個視窗", kind, when, len(snap["state"]["windows"])), "dim-label"))
            row.add(content)
            self.list.add(row)
        self.list.show_all()
        self.on_select(None, None)

    def chosen(self):
        row = self.list.get_selected_row()
        return row.snap if row else None

    def on_select(self, _list, row):
        for response in (self.RESTORE, self.ADD):
            self.set_response_sensitive(response, bool(row))
        self.rename.set_sensitive(bool(row))
        buffer = self.diff.get_buffer()
        buffer.set_text("")
        if not row:
            return
        lines = S.diff(self.current, row.snap["state"])
        put = lambda text, *tags: buffer.insert_with_tags_by_name(buffer.get_end_iter(), text, *tags)
        put(tr("回復後的變化（− 目前存檔，+ 快照）\n\n") if lines else tr("與目前存檔相同\n"))
        for line in lines:
            put(line + "\n", *({"+": ["add"], "-": ["del"]}.get(line[0], [])))

    def on_create(self, _button):
        try:
            self.store.snapshot(self.name.get_text().strip() or tr("未命名"))
        except (S.Invalid, OSError) as e:
            self.get_transient_for().notify_user(str(e), True)
        self.name.set_text("")
        self.fill()

    def on_rename(self, _button):
        snap = self.chosen()
        if snap:
            self.store.rename_snapshot(snap["path"], self.name.get_text().strip())
            self.name.set_text("")
            self.fill()


class Dashboard(Gtk.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title="Terminator Workspace",
                         default_width=1240, default_height=820)
        self.store = S.Store()
        self.ctx = None
        self.state, self.original, self.digest = None, None, None
        self.damaged = False
        self.busy = False
        self.editing = False  # in a SettingsDialog

        self.header = Gtk.HeaderBar(title="Terminator Workspace", show_close_button=True)
        self.set_titlebar(self.header)
        self.tools = box(False, 8)  # a line of its own, only in the backup mode
        self.tools.get_style_context().add_class("tools")

        def button(text, handler, end=False, css=None):
            b = Gtk.Button(label=text)
            b.connect("clicked", lambda *_: handler())
            if css:
                b.get_style_context().add_class(css)
            b.get_style_context().add_class("large")
            (self.tools.pack_end if end else self.tools.pack_start)(b, False, False, 0)
            return b
        modes = box(False, 0)
        modes.get_style_context().add_class("linked")
        self.backup_mode = Gtk.RadioButton(label=tr("備份模式"), draw_indicator=False,
                                           tooltip_text=tr("存檔、編輯與還原"))
        self.work_mode = Gtk.RadioButton(label=tr("工作模式"), draw_indicator=False, group=self.backup_mode,
                                         tooltip_text=tr("從左邊選一個視窗，在右邊直接操作"))
        why = desktop.unavailable()
        if why:
            self.work_mode.set_sensitive(False)
            modes.set_tooltip_text(why)
        for b in (self.backup_mode, self.work_mode):
            modes.add(b)
        self.header.pack_start(modes)
        for b in (self.backup_mode, self.work_mode):
            b.get_style_context().add_class("large")
        self.settings_button = Gtk.Button.new_from_icon_name("emblem-system-symbolic", Gtk.IconSize.BUTTON)
        self.settings_button.set_tooltip_text(tr("設定"))
        self.settings_button.get_style_context().add_class("narrow")
        self.settings_button.connect("clicked", lambda *_: self.on_settings())
        self.header.pack_end(self.settings_button)
        self.work_mode.connect("toggled", lambda *_: self.on_mode())
        self.places, self.names, self.waiting = {}, [], None
        self.save_button = button(tr("儲存現況"), self.on_save)
        self.restore_button = button(tr("還原管理"), self.on_restore)
        self.snapshot_button = button(tr("快照管理"), self.on_snapshots)
        self.apply_button = button(tr("套用編輯"), self.on_apply, True, "suggested-action")
        self.undo_button = button(tr("復原編輯"), self.on_undo, True)

        self.info = Gtk.InfoBar(show_close_button=True, no_show_all=True)
        self.info_label = label("", wrap=True, selectable=True, visible=True)
        self.info.get_content_area().add(self.info_label)
        self.info.connect("response", lambda bar, _r: bar.hide())
        self.hold = Gtk.InfoBar(message_type=Gtk.MessageType.WARNING, no_show_all=True)
        self.hold_label = label("", wrap=True, visible=True)
        self.hold.get_content_area().add(self.hold_label)
        self.hold.add_button(tr("還原…"), 1)
        self.hold.add_button(tr("不需要"), 2)
        self.hold.connect("response", self.on_offer)

        self.saved_view = LayoutView(tr("還沒有手動存檔。按「儲存現況」記下目前的工作區。"),
                                     self.on_select, self.on_delete, self.on_rename, self.on_add_tab,
                                     self.on_open, self.on_delete_tab, self.on_split, self.on_delete_pane)
        self.live_view = LayoutView(tr("沒有可讀取的 Terminator 視窗"), draggable=True)
        self.drag_timer, self.drag_place = 0, None
        self.partial = set()  # running windows that cannot be read completely
        self.live_problems = label("", "error", wrap=True, margin=8, no_show_all=True)
        self.extra = label("", wrap=True, margin=8, selectable=True, no_show_all=True)
        live = box(spacing=0)
        for w in (self.live_problems, self.live_view, self.extra):
            live.add(w)
        columns = Gtk.Paned(position=620)
        for title, view, child, add in (
                (tr("手動存檔（可編輯）"), self.saved_view, self.saved_view, columns.pack1),
                (tr("執行中（唯讀）"), self.live_view, live, columns.pack2)):
            column = box(spacing=0)
            head = box(False)
            head.get_style_context().add_class("band")
            head.set_size_request(-1, 30)
            name = label(title, "column")
            head.pack_start(name, False, False, 0)
            if view is self.saved_view:
                name.set_tooltip_text(tr("雙擊編輯，右鍵分割或刪除窗格"))
                head.pack_start(self.chooser(), True, True, 0)
            else:
                head.pack_start(label(tr("把視窗或 tab 拖到左邊可加入存檔"), "dim"), False, False, 0)
            head.pack_end(view.fold_all, False, False, 0)
            column.pack_start(head, False, False, 0)
            column.pack_start(scrolled(child), True, True, 0)
            add(column, True, False)
            if view is self.saved_view:
                column.drag_dest_set(Gtk.DestDefaults.ALL, DRAG, Gdk.DragAction.COPY)
                column.connect("drag-data-received", self.on_drop)
                column.connect("drag-motion", self.on_drag_motion)
                column.connect("drag-leave", self.on_drag_leave)
                column.get_style_context().add_class("drop-zone")
                column.get_style_context().add_class("side-saved")
        self.work = WorkList(self.on_work, self.on_work, self.on_work_session)
        self.work_problems = label("", "error", wrap=True, margin=8, no_show_all=True)
        work = box(spacing=0)
        work.add(self.work.fold_all)
        work.add(self.work_problems)
        work.add(self.work)
        self.modes = Gtk.Stack(hhomogeneous=False, vhomogeneous=False)
        self.modes.add_named(columns, "backup")
        self.modes.add_named(scrolled(work), "work")
        self.auto_label = label("", "dim", margin=6, ellipsize=Pango.EllipsizeMode.END)
        self.desktop = None  # while in the work mode
        self.place = None  # where it was before it was hidden
        self.short_title = label("", "heading", visible=True, ellipsize=Pango.EllipsizeMode.END)
        self.stats, self.shown_stats = box(False, 8), None
        self.stats.get_style_context().add_class("stats")
        outer = box(spacing=0)
        outer.pack_start(self.tools, False, False, 0)
        outer.pack_start(self.hold, False, False, 0)
        outer.pack_start(self.info, False, False, 0)
        outer.pack_start(self.stats, False, False, 0)
        outer.pack_start(self.modes, True, True, 0)
        outer.pack_start(self.auto_label, False, False, 0)
        self.add(outer)
        self.connect("delete-event", self.on_close)
        self.connect("notify::is-active", self.on_active)

        self.load()
        self.header.show_all()
        outer.show_all()  # the window itself is shown by open()
        self.backup_mode.grab_focus()
        self.stop = threading.Event()
        threading.Thread(target=self.poll, daemon=True).start()

    # --- settings

    def on_settings(self):
        language = i18n.current
        self.editing = True
        dialog = PreferencesDialog(self)
        dialog.run()
        dialog.destroy()
        self.editing = False
        if i18n.current != language:
            self.get_application().rebuild(self)

    # --- several saves

    def chooser(self):
        """Picks which of the user's saves is shown."""
        row = box(False, 2)
        self.saves, self.listed = Gtk.ComboBoxText(tooltip_text=tr("選擇要顯示哪一份手動存檔")), None
        for cell in self.saves.get_cells():
            cell.set_property("ellipsize", Pango.EllipsizeMode.END)
        self.saves.connect("changed", self.on_choose)

        def tool(icon, tip, handler):
            b = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
            b.set_relief(Gtk.ReliefStyle.NONE)
            b.set_tooltip_text(tip)
            b.connect("clicked", lambda *_: handler())
            return b
        self.rename_save = tool("document-edit-symbolic", tr("修改這份手動存檔的名稱"), self.on_rename_save)
        self.delete_save = tool("user-trash-symbolic", tr("刪除這份手動存檔"), self.on_delete_save)
        row.pack_start(self.saves, True, True, 0)
        row.pack_start(self.rename_save, False, False, 0)
        row.pack_start(self.delete_save, False, False, 0)
        return row

    def show_saves(self):
        found = self.store.saves()
        rows = [(s["key"], s["title"] + ("" if s["windows"] is None else
                 tr("　{} · {} 個視窗", s["saved_at"][5:16].replace("T", " "), s["windows"]))) for s in found]
        shown = rows, self.store.active
        if shown != self.listed and not self.saves.get_property("popup-shown"):
            self.listed = None  # the changes below are not the user's
            self.saves.remove_all()
            for key, text in rows:
                self.saves.append(key, text)
            self.saves.set_active_id(self.store.active)
            self.listed = shown
        for w in (self.saves, self.rename_save, self.delete_save):
            w.set_sensitive(bool(rows) and not self.busy)
        self.rename_save.set_sensitive(bool(self.state) and not self.busy)

    def on_choose(self, _combo):
        key = self.saves.get_active_id()
        if self.listed and key and key != self.store.active:
            # Not now: a question must not open inside the signal of the list
            GLib.idle_add(lambda: self.choose_save(key) and False)

    def choose_save(self, key):
        if self.settle_edits():
            try:
                self.store.switch(key)
            except (S.Invalid, OSError) as e:
                self.notify_user(str(e), True)
            else:
                self.info.hide()
            self.load(True)
        self.listed = None  # show what is active, also after "cancel"
        self.show_saves()

    def on_rename_save(self):
        if not self.settle_edits() or not self.state:
            return
        title = self.ask_title(tr("修改存檔名稱"), tr("修改"), self.store.title())
        if title and title != self.store.title():
            try:
                self.store.rename(title)
            except (S.Invalid, OSError) as e:
                self.notify_user(tr("沒有改名：{}", e), True)
            self.load()

    def on_delete_save(self):
        title = self.store.title()
        if self.ask(tr("要刪除手動存檔「{}」嗎？", title),
                    tr("不會影響執行中的視窗，也不會動到其他存檔。刪除前會留一份快照，可從「快照管理」找回。"),
                    tr("刪除")) != 0:
            return
        try:
            self.store.delete()
        except OSError as e:
            self.notify_user(tr("沒有刪除：{}", e), True)
            return
        self.load(True)
        self.notify_user(tr("已刪除「{}」，可從「快照管理」找回。", title))

    def ask_title(self, heading, button, title):
        dialog = SaveDialog(self, heading, button, title)
        ok = dialog.run() == Gtk.ResponseType.OK
        title = dialog.title()
        dialog.destroy()
        return title if ok else None

    # --- state

    @property
    def dirty(self):
        return self.state != self.original

    def load(self, other=False):
        """Read the save again; other: it is a different one than before."""
        self.saved_view.end_rename()
        before = [] if other else (self.state or {"windows": []})["windows"]
        try:
            self.state, self.digest = self.store.load()
            self.damaged = False
        except (S.Invalid, OSError) as e:
            self.state, self.digest, self.damaged = None, self.store.digest(), True
            self.notify_user(tr("無法讀取存檔：{}。可從「快照管理」回復舊版。", e), True)
        self.original = copy.deepcopy(self.state)
        self.keep_open(self.saved_view.opened, before)
        self.saved_view.selected = None
        self.refresh()
        self.saved_view.select(None)

    def keep_open(self, opened, before):
        """Open what was open among the windows shown before."""
        windows = (self.state or {"windows": []})["windows"]
        if len(windows) == len(before):  # most likely the same ones, read again
            self.saved_view.opened = {id(w) for w, b in zip(windows, before) if id(b) in opened}
        else:
            names = {S.window_label(b) for b in before if id(b) in opened}
            self.saved_view.opened = {id(w) for w in windows if S.window_label(w) in names}

    def take_edits(self, old):
        """Go on with what was not applied yet in another window."""
        self.places = old.places
        if old.dirty:
            self.state, self.original, self.digest = old.state, old.original, old.digest
        self.keep_open(old.saved_view.opened, (old.state or {"windows": []})["windows"])
        self.live_view.opened = set(old.live_view.opened)
        self.work.opened = set(old.work.opened)
        self.refresh()

    def refresh(self):
        windows = self.state["windows"] if self.state else []
        self.saved_view.update(windows, self.ctx)
        when = str((self.state or {}).get("saved_at", ""))[:19].replace("T", " ")
        edited = tr("● 有未套用的編輯　") if self.dirty else ""
        self.header.set_subtitle(edited + (tr("手動儲存於 {}", when) if when else tr("尚無手動存檔")))
        # Hardly any room in the work mode; the window itself keeps its title
        self.short_title.set_text(tr("● 未套用") if self.dirty else "")
        self.header.set_custom_title(self.short_title if self.desktop else None)
        for b, on in ((self.apply_button, self.dirty), (self.undo_button, self.dirty),
                      (self.restore_button, True), (self.save_button, True),
                      (self.snapshot_button, True)):
            b.set_sensitive(on and not self.busy)
        self.settings_button.set_sensitive(not self.busy)
        self.show_saves()
        self.show_offer()

    def show_offer(self):
        state = autosave.offer(self.store)
        if state:
            when = str(state.get("saved_at", ""))[:16].replace("T", " ")
            self.hold_label.set_text(tr("電腦重新開機過。重開機前最後的自動儲存是 {}，{} 個視窗。", when, len(state["windows"])))
        self.hold.set_visible(bool(state))
        meta = autosave.read(self.store)
        if meta.get("last_run"):
            when = GLib.DateTime.new_from_unix_local(int(meta["last_run"])).format("%m/%d %H:%M")
            self.auto_label.set_text(tr("背景自動儲存 {}：{}", when, tr(str(meta.get("last_result")))))

    def on_offer(self, _bar, response):
        if response == 1:
            self.on_restore("reboot")
        else:
            autosave.dismiss(self.store)
            self.refresh()

    def edited(self):
        self.refresh()

    def on_select(self, index):
        self.saved_view.select(index)

    def on_open(self, index, name_first=False):
        """Edit a pane in a window of its own, which saves by itself."""
        self.saved_view.end_rename()
        self.saved_view.select(index)
        terms = list(S.all_terminals(self.state))
        window, tab, _, term = terms[index]
        number = next(i for i, t in enumerate(window["tabs"]) if t is tab)
        pane = next(i for i, (_, x) in enumerate(S.terminals(tab["layout"])) if x is term)
        dialog = SettingsDialog(self, window, number, pane, name_first)
        self.editing = True
        try:
            while True:
                answer = dialog.run()
                # Escape is pressed easily, so it does not throw edits away
                if answer == Gtk.ResponseType.DELETE_EVENT and dialog.changed:
                    if self.ask(tr("要放棄修改嗎？"), tr("這個小視窗裡的修改還沒有儲存。"), tr("放棄修改"),
                                parent=dialog) != 0:
                        continue
                break
            result = dialog.copy
        finally:
            dialog.destroy()
            self.editing = False
        if answer == Gtk.ResponseType.OK:
            window.clear()
            window.update(result)
            self.edited()
            self.on_apply()

    def on_rename(self, target, name):
        """target: a window or a tab of the save. None takes the name away."""
        if name is None:
            target.pop("name", None)
        else:
            target["name"] = name
        self.edited()

    def on_add_tab(self, number):
        """A new tab with one shell, in the directory of the tab shown now."""
        window, view = self.state["windows"][number], self.saved_view
        shown = window["tabs"][view.notebooks[number].get_current_page()]
        cwd = next(t["cwd"] for _, t in S.terminals(shown["layout"]))
        window["tabs"].append({"name": "", "layout": {"type": "Terminal", "cwd": cwd, "programs": {}}})
        tab = len(window["tabs"]) - 1

        def show():
            self.edited()
            view.notebooks[number].set_current_page(tab)
            terms = list(S.all_terminals(self.state))
            self.on_select(next(i for i, x in enumerate(terms) if x[1] is window["tabs"][tab]))
            view.rename_tab(number, tab)
            return False
        # Not now: this runs inside a signal of a button that is being replaced
        GLib.idle_add(show)

    def on_drag_motion(self, column, _context, x, y, _time):
        self.drag_place = column, x, y
        if not self.drag_timer:
            self.drag_timer = GLib.timeout_add(30, self.on_drag_hold)
        self.mark_target()
        return False

    def on_drag_leave(self, *_):  # also just before a drop
        if self.drag_timer:
            GLib.source_remove(self.drag_timer)
            self.drag_timer = 0
        self.saved_view.mark(None)

    def mark_target(self):
        dragged = self.live_view.dragged
        if dragged and dragged[2] is not None:
            self.saved_view.mark(self.saved_view.window_at(*self.drag_place))

    def on_drag_hold(self):
        """Scroll while something is held near the upper or lower edge: the
        wheel does not work during a drag."""
        column, x, y = self.drag_place
        scroller = self.saved_view.get_ancestor(Gtk.ScrolledWindow)
        y = column.translate_coordinates(scroller, x, y)[1]
        below = y - (scroller.get_allocated_height() - EDGE)
        step = max(below, 0) or min(y - EDGE, 0)
        if step:
            adjustment = scroller.get_vadjustment()
            adjustment.set_value(adjustment.get_value() + max(-EDGE, min(step, EDGE)) / 3)
            self.mark_target()
        return True

    def on_drop(self, column, _context, x, y, *_):
        dragged, self.live_view.dragged = self.live_view.dragged, None
        if dragged:  # not now: a question must not hold up the end of the drag
            onto = self.saved_view.window_at(column, x, y)
            GLib.idle_add(lambda: self.take_over(*dragged, onto) and False)

    def take_over(self, key, window, tab=None, onto=None):
        """Put a running window into the save, or only one tab of it into the
        saved window number `onto`; it has to be applied."""
        if self.busy or self.editing:
            return
        name = S.window_label(window)
        if self.damaged:
            self.notify_user(tr("存檔已損壞，請先從「快照管理」回復，或移走 ") + self.store.path, True)
            return
        if key in self.partial:
            self.notify_user(tr("沒有加入「{}」：有放大中的窗格，看不到其他窗格；請先還原大小。", name), True)
            return
        if tab is not None and onto is not None:
            self.take_over_tab(window["tabs"][tab], tab, onto)
            return
        if tab is not None:  # beside the windows: one of its own
            window["tabs"], window["active_tab"] = [window["tabs"][tab]], 0
            window["name"] = ""
            known = None
            if self.state and S.tab_counterpart(self.state, window["tabs"][0]):
                self.notify_user(tr("存檔裡已經有這個 tab。要更新或移動它，請拖到左邊的某個視窗上。"), True)
                return
        else:
            known = S.counterpart(self.state, window) if self.state else None
        answer = 1
        if known is not None:
            answer = self.ask_known(tr("視窗：「{}」", S.window_label(self.state["windows"][known])), tr("取代"))
            if answer is None:
                return
        self.saved_view.end_rename()
        remarks = []
        if not self.state:
            self.state = capture.new_state([])
        windows = self.state["windows"]
        if answer == 0:
            remarks = S.carry_over({"windows": [windows[known]]}, {"windows": [window]})
            opened = id(windows[known]) in self.saved_view.opened
            windows[known] = window
            if opened:
                self.saved_view.opened.add(id(window))
        else:
            windows.append(window)
            known = len(windows) - 1
        self.saved_view.selected = None
        self.edited()
        GLib.timeout_add(100, self.saved_view.reveal, known)
        self.notify_user("\n".join(
            [tr("已{}「{}」。按「套用編輯」寫入存檔，或按「復原編輯」取消。",
                tr("更新") if answer == 0 else tr("加入"), S.window_label(window))] + remarks), bool(remarks))

    def ask_known(self, what, first):
        """0 to update what the save has, 1 to add another one, or None."""
        self.editing = True  # keep the save as it is while asking
        try:
            return self.ask(
                tr("存檔裡已經有這個{}", what),
                tr("「{}」會更新成執行中的樣子，並盡量保留你取的名稱和自訂指令。\n「另外新增」會保留原本的，但還原時同一個工作可能會開兩次。", first), first, tr("另外新增"))
        finally:
            self.editing = False

    def take_over_tab(self, tab, index, onto):
        windows, view = self.state["windows"], self.saved_view
        target, remarks, answer = windows[onto], [], 1
        known = S.tab_counterpart(self.state, tab, onto)
        if known:
            home = windows[known[0]]
            old = home["tabs"][known[1]]
            answer = self.ask_known(
                tr(" tab：「{}」的「{}」", S.window_label(home), S.tab_label(old, known[1])),
                tr("取代") if home is target else tr("移到這裡"))
            if answer is None:
                return
        view.end_rename()
        if answer == 0:
            remarks = S.carry_over(*({"windows": [{"tabs": [t]}]} for t in (old, tab)))
            if home is target:
                target["tabs"][known[1]] = tab
            else:
                del home["tabs"][known[1]]
                if not home["tabs"]:
                    windows.remove(home)
                    view.notebooks.pop(known[0])  # the others keep their open tab
        if answer == 1 or home is not target:
            target["tabs"].append(tab)
        number = next(i for i, w in enumerate(windows) if w is target)
        page = next(i for i, t in enumerate(target["tabs"]) if t is tab)
        view.selected = None
        view.opened.add(id(target))
        self.edited()
        view.notebooks[number].set_current_page(page)
        GLib.timeout_add(100, view.reveal, number)
        done = tr("加入") if answer == 1 else tr("更新") if home is target else tr("移動並更新")
        self.notify_user("\n".join(
            [tr("已{}「{}」的 tab「{}」。按「套用編輯」寫入存檔，或按「復原編輯」取消。",
                done, S.window_label(target), S.tab_label(tab, index))] + remarks), bool(remarks))

    def on_split(self, index, kind):
        """A new shell beside or below a pane of the save."""
        terms = [x[3] for x in S.all_terminals(self.state)]
        S.split(terms[index], kind)
        self.saved_view.selected = index + 1  # the new one follows its origin
        self.edited()

    def on_delete_pane(self, index):
        window, tab, path, term = list(S.all_terminals(self.state))[index]
        if not path:
            number = next(i for i, w in enumerate(self.state["windows"]) if w is window)
            self.on_delete_tab(number, next(i for i, t in enumerate(window["tabs"]) if t is tab))
            return
        name = S.describe(term, self.ctx)
        S.remove(tab["layout"], term)
        self.saved_view.selected = None
        self.edited()
        self.notify_user(tr("已移除「{}」的窗格「{}」。按「套用編輯」寫入存檔，或按「復原編輯」取消。", S.window_label(window), name))

    def on_delete_tab(self, number, tab):
        """Drop a tab from the save, and its window if there is no other."""
        window, view = self.state["windows"][number], self.saved_view
        if len(window["tabs"]) == 1:
            self.on_delete(number)
            return
        view.end_rename()
        page = view.notebooks[number].get_current_page()
        removed = window["tabs"].pop(tab)
        page = min(page - (tab < page), len(window["tabs"]) - 1)
        view.selected = None

        def show():
            self.edited()
            view.notebooks[number].set_current_page(page)
            return False
        # Not now: this runs inside a signal of a button that is being replaced
        GLib.idle_add(show)
        self.notify_user(tr("已移除「{}」的 tab「{}」。按「套用編輯」寫入存檔，或按「復原編輯」取消。",
                            S.window_label(window), S.tab_label(removed, tab)))

    def on_delete(self, number):
        """Drop a window from the save; like any edit, it has to be applied."""
        window = self.state["windows"].pop(number)
        self.saved_view.notebooks.pop(number)  # the others keep their open tab
        self.saved_view.selected = None
        # Not now: this runs inside a signal of a button that is being replaced
        GLib.idle_add(lambda: self.edited() and False)
        self.notify_user(tr("已移除視窗 {}「{}」。按「套用編輯」寫入存檔，或按「復原編輯」取消。", number + 1, S.window_label(window)))

    # --- live side

    def poll(self):
        while not self.stop.is_set():
            try:
                found = capture.capture()
                found["background"] = capture.unattached(found["ctx"])
            except Exception as e:
                found = e
            GLib.idle_add(self.on_live, found)
            self.stop.wait(INTERVAL if self.get_visible() else HIDDEN_INTERVAL)

    def on_live(self, found):
        if self.stop.is_set():
            return False
        if isinstance(found, Exception):
            problems = [tr("無法讀取現況：{}", found)]
        else:
            self.ctx, problems = found["ctx"], found["problems"] + found["warnings"]
            self.partial = found["partial"]
            self.live_view.update(found["windows"], self.ctx, found["keys"])
            self.show_extra()
            self.show_stats(len(found["windows"]))
            self.places = dict(zip(found["keys"], found["places"]))
            self.work.update(found["windows"], found["keys"], found["places"],
                             found["background"], self.ctx)
            self.show_opened()
            self.names = [S.window_label(w) for w in found["windows"]]
            self.get_application().show_tray()
        self.live_problems.set_text("\n".join(f"⚠ {p}" for p in problems))
        self.live_problems.set_visible(bool(problems))
        self.work_problems.set_text(self.live_problems.get_text())
        self.work_problems.set_visible(bool(problems))
        if not self.busy and not self.editing and self.store.digest() != self.digest:
            if self.dirty:
                self.notify_user(tr("存檔已被其他程式更新。套用編輯時會詢問要保留哪一份。"), True)
            else:
                self.load()
        self.refresh()
        return False

    def show_stats(self, windows):
        live = {k: (self.ctx.data[k] or {}).get("live", []) for k in CONVERSATIONS}
        states = [c["status"] for found in live.values() for c in found]
        stats = (("windows", windows, tr("視窗", windows)),
                 ("tmux", len((self.ctx.data["tmux"] or {}).get("sessions") or {}), "tmux"),
                 *((k, len(found), BY_KEY[k].label) for k, found in live.items()),
                 ("busy", states.count("busy"), tr("忙碌")),
                 ("idle", states.count("idle"), tr("閒置")))
        if stats == self.shown_stats:
            return
        self.shown_stats = stats
        clear(self.stats)
        for kind, number, text in stats:
            tile = box(False, 6)
            for name in ("tile", kind) + (() if number else ("zero",)):
                tile.get_style_context().add_class(name)
            tile.add(label(str(number), "number"))
            tile.add(label(text, "caption"))
            self.stats.add(tile)
            tile.show_all()

    def show_extra(self):
        """Programs that run now but would not come back with a restore."""
        saved = {}
        for _, _, _, term in S.all_terminals(self.state or {"windows": []}):
            for key, data in S.all_programs(term):
                if key in BY_KEY:
                    saved.setdefault(key, set()).add(BY_KEY[key].identity(data))
        lines = []
        for key in CONVERSATIONS:
            for c in (self.ctx.data[key] or {}).get("live", []):
                if c["session_id"] and c["session_id"] not in saved.get(key, ()):
                    lines.append(f"{BY_KEY[key].label}: {c['name'] or c['session_id']}　{short(c['cwd'] or '?')}")
        for s in ((self.ctx.data["tmux"] or {}).get("sessions") or {}).values():
            if s["name"] not in saved.get("tmux", ()):
                lines.append(f"tmux: {s['name']}")
        text = tr("執行中但不在存檔裡\n") + "\n".join(f"  {x}" for x in lines)
        if lines and self.extra.get_text() != text:
            self.extra.set_text(text)
        self.extra.set_visible(bool(lines))

    # --- work mode

    def on_mode(self):
        """Change between the two modes; edits of the save are kept."""
        work = self.work_mode.get_active()
        if work == bool(self.desktop):
            return
        self.saved_view.end_rename()
        self.info.hide()
        self.stats.set_visible(not work)
        self.tools.set_visible(not work)
        self.modes.set_visible_child_name("work" if work else "backup")
        if work:
            self.work.mark(None)
            self.desktop = desktop.Desktop(self)
            self.desktop.enter()
        else:
            self.waiting = None
            self.desktop.leave()
            self.desktop = None
        self.refresh()

    def on_active(self, *_):
        if self.desktop and self.is_active():
            self.desktop.accompany()

    def find(self, where, place):
        """The X window of a running window, or None after telling why not."""
        xid = where.find(place)
        if xid is None and session.wayland() and not place["xid"]:
            self.notify_user(tr("這個 Terminator 以 Wayland 方式執行，不能移到右邊。請執行 ./install.sh，關閉它的所有視窗後再重新開啟。"), True)
            return None
        if xid is None:
            self.notify_user(tr("無法確定是桌面上的哪一個視窗。請執行 ./install.sh --plugin-only 更新外掛，再重新開啟 Terminator。"), True)
            return None
        return xid

    @staticmethod
    def focus_terminal(place, xid):
        """Typing must work at once, whatever was clicked in the window last."""
        def ask():
            try:
                capture.focus(place["terminator"], xid)
            except OSError:
                pass  # the window itself is there; a click into it does the same
        threading.Thread(target=ask, daemon=True).start()

    def on_work(self, key, shell=None):
        """Put a running window beside the list, with the tab of this shell."""
        place = self.places.get(key)
        if not self.desktop or not place:
            return
        xid = self.find(self.desktop, place)
        if xid is None:
            return
        self.info.hide()
        self.work.mark(key, shell)

        def done(error):
            if error:
                self.notify_user(error, True)
        self.desktop.bring(xid, done)
        if shell is None or len(place["shells"]) < 2:
            self.focus_terminal(place, xid)
            return

        def shown(result):
            if result is None:
                self.notify_user(tr("視窗已放到右邊，但外掛是舊版，不能切換到選取的 tab。請執行 "
                                    "./install.sh --plugin-only，再重新開啟 Terminator。"), True)
            elif result is not True:
                self.notify_user(tr("沒有找到這個窗格；它可能剛關閉，或被放大中的窗格蓋住。"), True)
            return False

        def ask():
            try:
                result = capture.show(place["terminator"], shell)
            except OSError as e:
                result = e
            GLib.idle_add(shown, result)
        threading.Thread(target=ask, daemon=True).start()

    def on_work_session(self, name):
        """Open a window on a tmux session that is running in the background."""
        if self.busy or self.waiting:
            return
        self.work.mark("background", name)
        self.notify_user(tr("正在開啟 tmux「{}」…", name))

        def work():
            ctx = Context(procs.read_all())
            term = {"type": "Terminal", "cwd": os.path.expanduser("~"),
                    "programs": {"tmux": {"session": name}}}
            if not BY_KEY["tmux"].exists(term["programs"]["tmux"], ctx):
                raise RuntimeError(tr("tmux「{}」已經結束", name))
            state = capture.new_state([{"name": name, "tabs": [{"name": "", "layout": term}]}])
            return restore.launch(restore.plan(state, ctx))

        def done(result):
            if isinstance(result, Exception):
                self.notify_user(tr("無法開啟：{}", result), True)
            elif self.desktop:  # its window appears a little later
                self.waiting = result, GLib.get_monotonic_time() + 15 * 10**6
        self.background(work, done)

    def show_opened(self):
        """Bring the window that on_work_session() opened, once it is there."""
        if not self.waiting:
            return
        pid, until = self.waiting
        key = next((k for k, p in self.places.items() if p["terminator"] == pid), None)
        if key is not None and self.desktop.find(self.places[key]) is not None:
            self.waiting = None
            self.info.hide()
            self.on_work(key, self.places[key]["shells"][0])
        elif GLib.get_monotonic_time() > until:
            self.waiting = None
            self.notify_user(tr("新視窗沒有出現；請看看它是否開在別處。"), True)

    # --- messages

    def notify_user(self, text, problem=False):
        self.info.set_message_type(Gtk.MessageType.WARNING if problem else Gtk.MessageType.INFO)
        self.info_label.set_text(text)
        self.info.show()

    def ask(self, title, text, *buttons, parent=None):
        """Index of the chosen button, or None for cancel."""
        dialog = Gtk.MessageDialog(transient_for=parent or self, modal=True, text=title,
                                   secondary_text=text, message_type=Gtk.MessageType.QUESTION)
        dialog.add_button(tr("取消"), Gtk.ResponseType.CANCEL)
        for i, b in enumerate(buttons):
            dialog.add_button(b, i)
        answer = dialog.run()
        dialog.destroy()
        return answer if answer >= 0 else None

    def background(self, work, done):
        """Run work() off the UI thread, then done(result or exception)."""
        self.busy = True
        self.refresh()

        def finish(result):
            self.busy = False
            done(result)
            self.refresh()
            return False

        def target():
            try:
                result = work()
            except Exception as e:
                result = e
            GLib.idle_add(finish, result)
        threading.Thread(target=target, daemon=True).start()

    # --- actions

    def on_apply(self):
        """Write the edits. Returns whether nothing is left unsaved."""
        if not self.dirty:
            return True
        expected = self.digest
        while True:
            try:
                self.digest = self.store.write(self.state, expected, noop("套用編輯"))
            except S.Conflict:
                answer = self.ask(tr("存檔已被其他程式更新"), tr("覆蓋時，對方的版本會保留在快照裡。"),
                                  tr("放棄我的編輯並重新載入"), tr("用我的編輯覆蓋"))
                if answer == 0:
                    self.load()
                if answer != 1:
                    return False
                expected = self.store.digest()
                continue
            except (S.Invalid, OSError, ValueError) as e:
                self.notify_user(tr("沒有寫入：{}", e), True)
                return False
            self.original = copy.deepcopy(self.state)
            self.refresh()
            self.notify_user(tr("已寫入存檔，下次還原時生效。"))
            return True

    def on_undo(self):
        self.info.hide()
        self.load()

    def settle_edits(self):
        """Edits must be applied or dropped first. Returns whether to go on."""
        if not self.dirty:
            return True
        answer = self.ask(tr("有未套用的編輯"), tr("要先套用嗎？"), tr("放棄編輯"), tr("套用"))
        if answer == 0:
            self.load()
            return True
        return answer == 1 and self.on_apply()

    def on_save(self):
        """Ask where to: a save of its own, or in place of the one shown."""
        if self.damaged:
            self.notify_user(tr("這份存檔已損壞。請先選擇或刪除它，或從「快照管理」回復。"), True)
            return
        if not self.settle_edits():
            return
        dialog = SaveDialog(self, tr("儲存現況"), tr("儲存"), self.store.unique(time.strftime("%m/%d %H:%M")),
                            self.store.title() if self.state else None)
        ok = dialog.run() == Gtk.ResponseType.OK
        title = None if dialog.replaces() else dialog.title()
        dialog.destroy()
        if ok:
            self.save(title)

    def save(self, title, partial=False):
        """title: of a new save, or None to replace the one shown."""
        def done(result):
            if isinstance(result, Exception):
                self.notify_user(tr("沒有儲存：{}", result), True)
                return
            ok, problems, warnings = result
            if ok:
                self.load(bool(title))
                self.notify_user("\n".join([tr("已儲存為「{}」。", self.store.title())] + problems + warnings),
                                 bool(problems or warnings))
            elif problems and not partial and self.live_view.panes:
                if self.ask(tr("有視窗讀不到"), "\n".join(problems), tr("只儲存讀得到的部分")) == 0:
                    GLib.idle_add(lambda: self.save(title, True) and False)
            else:
                self.notify_user(tr("沒有儲存：") + "\n".join(problems), True)
        self.background(lambda: capture.save(self.store, partial, title), done)

    def on_restore(self, key="manual"):
        if not self.settle_edits():
            return
        sources = autosave.sources(self.store)
        if not sources:
            self.notify_user(tr("還沒有可以還原的存檔。"), True)
            return

        def show(ctx):
            if isinstance(ctx, Exception):
                self.notify_user(tr("無法準備還原：{}", ctx), True)
                return
            dialog = RestoreDialog(self, sources, ctx, key)
            ok, selected = dialog.run() == Gtk.ResponseType.OK, dialog.selected()
            state = dialog.state
            dialog.destroy()
            if ok and selected:
                # Plan again: something may have started while the dialog was open
                GLib.idle_add(lambda: self.background(
                    lambda: restore.launch(restore.plan(
                        state, Context(procs.read_all()), selected)), launched) and False)

        def launched(result):
            if isinstance(result, Exception):
                self.notify_user(tr("還原失敗：{}", result), True)
            else:
                autosave.restored(self.store)
                self.notify_user(tr("已開啟選取的視窗。"))
        self.background(lambda: Context(procs.read_all()), show)

    def on_snapshots(self):
        if not self.settle_edits():
            return
        dialog = SnapshotDialog(self, self.store, self.state or {"windows": []})
        answer = dialog.run()
        chosen = dialog.chosen() if answer in (SnapshotDialog.RESTORE, SnapshotDialog.ADD) else None
        dialog.destroy()
        if not chosen:
            return
        state = {k: v for k, v in chosen["state"].items() if k != "title"}
        try:
            if answer == SnapshotDialog.ADD:
                when = str(chosen.get("created", ""))[5:16].replace("-", "/").replace("T", " ")
                title = chosen.get("name") or f"{chosen['state'].get('title') or tr('快照')} {when}"
                self.store.create(state, self.store.unique(title))
                self.load(True)
                self.notify_user(tr("已加為新的手動存檔「{}」，其他存檔沒有變動。", self.store.title()))
                return
            if self.damaged:
                os.replace(self.store.path, self.store.path + ".damaged")
                self.digest = None
            self.store.write(state, self.digest, noop("回復快照"))
        except (S.Conflict, S.Invalid, OSError) as e:
            self.notify_user(tr("沒有回復：{}", e), True)
            return
        self.load()
        self.notify_user(tr("已取代「{}」，原本的版本也已建立快照。", self.store.title()))

    # --- top bar

    @staticmethod
    def questions():
        return [w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.Dialog) and w.get_mapped()]

    def occupied(self):
        """Whether a dialog is open; it has to be answered first."""
        return self.busy or bool(self.questions())

    def open(self):
        """Show the window, where it was if it had been hidden."""
        place, self.place = self.place, None
        desktop.present(self)
        if place:
            x, y, width, height, maximised = place
            self.resize(width, height)
            self.move(x, y)
            if maximised:
                self.maximize()
        for dialog in self.questions():
            desktop.present(dialog)

    def tray_open(self, then=None):
        self.open()
        if then and not self.occupied():
            then()

    def tray_work(self):
        # The window must be on the screen before it can be moved
        self.tray_open(lambda: GLib.timeout_add(100, lambda: self.work_mode.set_active(True) and False))

    def tray_window(self, key):
        """Go to a running window, without changing where it is."""
        place = self.places.get(key)
        if self.desktop:
            self.on_work(key)
            return
        why = desktop.unavailable()
        if why:
            self.open()
            self.notify_user(why, True)
            return
        self.realize()  # the time of the X server is asked through it
        where = desktop.Desktop(self)
        xid = place and self.find(where, place)
        if place and xid is None:
            self.open()  # it tells why
        elif not place or not where.show(xid):
            self.open()
            self.notify_user(tr("找不到這個視窗，可能剛關閉"), True)
        else:
            self.focus_terminal(place, xid)

    def tray_quit(self):
        if self.occupied() or self.dirty:
            self.open()
        if not self.occupied() and self.settle_edits():
            self.end()
            self.destroy()

    def entries(self):
        """The menu of the icon; see Tray.update()."""
        windows = [(name, lambda key=key: self.tray_window(key))
                   for key, name in zip(self.places, self.names)]
        return [(tr("開啟 dashboard"), self.tray_open),
                (tr("工作模式"), None if desktop.unavailable() else self.tray_work), None,
                *(windows or [(tr("沒有可讀取的 Terminator 視窗"), None)]), None,
                (tr("儲存現況…"), lambda: self.tray_open(self.on_save)),
                (tr("還原…"), lambda: self.tray_open(self.on_restore)), None,
                (tr("結束"), self.tray_quit)]

    def on_close(self, *_):
        if not self.settle_edits():
            return True
        if not self.get_application().in_tray():
            self.end()
            return False
        # Goes on in the top bar
        self.place = (self.desktop and self.desktop.own) or (
            *self.get_position(), *self.get_size(), self.is_maximized())
        self.backup_mode.set_active(True)  # puts the windows back
        self.info.hide()
        self.hide()
        return True

    def end(self):
        self.stop.set()
        if self.desktop:
            self.desktop.leave(own=False)
            self.desktop = None


class App(Gtk.Application):
    def __init__(self, wait=0):
        """wait: start with the icon in the top bar only, and open the window
        if there is none after so many milliseconds; 0 opens it at once."""
        # A separate state folder (used for testing) gets its own instance
        flags = Gio.ApplicationFlags.NON_UNIQUE if os.environ.get("TWS_STATE_DIR") \
            else Gio.ApplicationFlags.FLAGS_NONE
        super().__init__(application_id="io.github.icegod2.TerminatorWorkspace", flags=flags)

        self.provider = self.tray = None
        self.wait = wait

    def in_tray(self):
        """Whether the icon in the top bar is there to open the window again."""
        return settings.values["tray"] and not tray.missing(self.tray)

    def dashboard(self):
        return next((w for w in self.get_windows() if isinstance(w, Dashboard) and not w.stop.is_set()), None)

    def show_tray(self):
        window = self.dashboard()
        if window:
            self.tray.update(settings.values["tray"], window.entries())

    def paint(self):
        """Use the chosen colors, also in windows that are open."""
        if not self.provider:
            self.provider = Gtk.CssProvider()
            Gtk.Settings.get_default().set_property("gtk-application-prefer-dark-theme", True)
            Gtk.StyleContext.add_provider_for_screen(
                Gdk.Screen.get_default(), self.provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.provider.load_from_data(theme.css())

    def do_activate(self):
        window = self.dashboard()
        if not window:
            settings.load()
            self.paint()
            self.tray = self.tray or tray.Tray(self.show_tray)
            window = Dashboard(self)
            self.show_tray()
            wait, self.wait = self.wait, 0
            if wait and settings.values["tray"] and self.tray.library:
                # The top bar may be ready a little later than this program
                def look():
                    if not (self.in_tray() or window.get_visible() or window.stop.is_set()):
                        window.open()
                    return False  # only once: the icon is also gone while the screen is locked
                GLib.timeout_add(wait, look)
                return
        window.open()

    def rebuild(self, old):
        """Replace the window by one in the language chosen now. Edits, the
        place on the screen and the work mode stay."""
        work, shown = old.desktop, old.work.shown
        x, y, width, height, maximised = (work and work.own) or (
            *old.get_position(), *old.get_size(), old.is_maximized())
        if work:
            work.leave(own=False)
            old.desktop = None
        old.stop.set()
        new = Dashboard(self)
        new.take_edits(old)
        if not maximised:
            new.resize(width, height)
        new.move(x, y)
        if maximised:
            new.maximize()
        new.present()
        old.destroy()
        if work:
            def resume():
                new.work_mode.set_active(True)
                new.on_work(*shown)
                return False
            GLib.timeout_add(300, resume)  # once it is where it belongs


def run(wait=0):
    if not Gdk.Display.get_default():
        print(tr("錯誤：連不上桌面；請在桌面的終端機執行 tws"), file=sys.stderr)
        return 1
    # Closing the terminal it was started from must not end the dashboard
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    return App(wait).run([])
