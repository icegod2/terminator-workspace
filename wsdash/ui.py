"""GTK window: the saved workspace next to what is running now."""
import copy
import json
import os
import shlex
import signal
import threading

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from . import autosave, capture, procs, restore, store as S  # noqa: E402
from .providers import BY_KEY, PROVIDERS, Context, validate_programs  # noqa: E402

INTERVAL = 2.0
CELLS = 20  # resolution of the split drawing
CSS = b"""
.pane { padding: 6px; border-radius: 4px; }
.pane.selected { border: 2px solid @theme_selected_bg_color; }
.st-ok { color: #2e9e4f; } .st-off { color: #8a8a8a; } .st-bad { color: #d14334; }
.error { color: #d14334; }
.heading { font-weight: bold; }
"""


def label(text="", css=None, **props):
    props.setdefault("xalign", 0)
    w = Gtk.Label(label=text, **props)
    if css:
        w.get_style_context().add_class(css)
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


class Pane(Gtk.Button):
    """One terminal in the drawing."""

    def __init__(self, on_click):
        super().__init__()
        self.get_style_context().add_class("pane")
        self.content = box(spacing=2, valign=Gtk.Align.CENTER)
        self.add(self.content)
        self.shown = None
        if on_click:
            self.connect("clicked", on_click)
        else:
            self.set_focus_on_click(False)

    def show_term(self, term, ctx):
        rows = []
        for key, data in term["programs"].items():
            provider = BY_KEY.get(key)
            if not provider:
                rows.append((f"{key}（不支援的項目）", "", "off"))
                continue
            status = provider.status(data, ctx) if ctx else None
            rows.append((provider.describe(data, ctx), status.text if status else "",
                         status.level if status else "off"))
        for w, n, inner in S.inner_panes(term):
            for key, data in inner["programs"].items():
                if key in BY_KEY:
                    status = BY_KEY[key].status(data, ctx) if ctx else None
                    rows.append((f"  [{w['index']}.{n}] {BY_KEY[key].describe(data, ctx)}",
                                 status.text if status else "", status.level if status else "off"))
        if not any(k in term["programs"] for k in ("claude", "command")) and term.get("foreground"):
            rows.append((os.path.basename(term["foreground"][0]), "", "off"))
        if not rows:
            rows.append(("shell", "", "off"))
        missing = not os.path.isdir(term["cwd"])
        content = (rows, term["cwd"], missing)
        if content == self.shown:
            return
        self.shown = content
        clear(self.content)
        for text, status, level in rows:
            line = box(False, 6)
            line.pack_start(label(text, ellipsize=Pango.EllipsizeMode.END), False, True, 0)
            if status:
                line.pack_start(label(f"● {status}", f"st-{level}",
                                      ellipsize=Pango.EllipsizeMode.END), False, True, 0)
            self.content.add(line)
        self.content.add(label(short(term["cwd"]) + ("（目錄不存在）" if missing else ""),
                               "st-bad" if missing else "st-off",
                               ellipsize=Pango.EllipsizeMode.MIDDLE))
        self.set_tooltip_text("\n".join(
            [f"{k}: " + ", ".join(v for v in d.values() if isinstance(v, str))
             for k, d in S.all_programs(term) if isinstance(d, dict)] + [term["cwd"]]))
        self.show_all()


class LayoutView(Gtk.Box):
    """Windows, tabs and splits, drawn roughly to scale."""

    def __init__(self, empty_text, on_select=None, on_delete=None):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10, border_width=8)
        self.empty_text, self.on_select, self.on_delete = empty_text, on_select, on_delete
        self.signature = None
        self.panes, self.notebooks, self.titles, self.tab_labels = [], [], [], []
        self.selected = None

    @staticmethod
    def shape(node):
        if node["type"] == "Terminal":
            return "T"
        return [node["type"], node["ratio"], [LayoutView.shape(c) for c in node["children"]]]

    def update(self, windows, ctx):
        signature = json.dumps([[self.shape(t["layout"]) for t in w["tabs"]] for w in windows])
        if signature != self.signature:
            self.signature = signature
            self.rebuild(windows)
        for w, title in zip(windows, self.titles):
            auto = f"（{w['auto_name']}）" if not w.get("name") and w.get("auto_name") else ""
            title.set_text(w.get("name") or f"未命名視窗{auto}")
        tabs = [(i, t) for w in windows for i, t in enumerate(w["tabs"])]
        for (i, t), tab in zip(tabs, self.tab_labels):
            tab.set_text(S.tab_label(t, i))
        terms = [x[3] for x in S.all_terminals({"windows": windows})]
        for term, pane in zip(terms, self.panes):
            pane.show_term(term, ctx)

    def rebuild(self, windows):
        pages = [n.get_current_page() for n in self.notebooks]
        clear(self)
        self.panes, self.notebooks, self.titles, self.tab_labels = [], [], [], []
        if not windows:
            self.add(label(self.empty_text, "st-off", wrap=True))
        for n, w in enumerate(windows):
            title = label("", "heading", ellipsize=Pango.EllipsizeMode.END)
            notebook = Gtk.Notebook(scrollable=True)
            self.titles.append(title)
            # First pane number and terminals of every tab in this window
            tab_panes = []
            if self.on_select:
                notebook.connect("button-press-event", self.on_tab_click, tab_panes)
            for t in w["tabs"]:
                tab = label()
                self.tab_labels.append(tab)
                tab_panes.append((len(self.panes), [x for _, x in S.terminals(t["layout"])]))
                grid = self.draw(t["layout"])
                grid.set_border_width(6)
                grid.set_size_request(-1, 190)
                notebook.append_page(grid, tab)
            heading = box(False)
            heading.pack_start(title, True, True, 0)
            if self.on_delete:
                button = Gtk.Button.new_from_icon_name("user-trash-symbolic", Gtk.IconSize.BUTTON)
                button.set_relief(Gtk.ReliefStyle.NONE)
                button.set_tooltip_text("從手動存檔刪除這個視窗（不會關閉執行中的視窗）")
                button.connect("clicked", lambda _b, n=n: self.on_delete(n))
                heading.pack_end(button, False, False, 0)
            self.pack_start(heading, False, False, 0)
            self.pack_start(notebook, False, False, 0)
            notebook.show_all()
            if n < len(pages):
                notebook.set_current_page(pages[n])
            self.notebooks.append(notebook)
        self.show_all()
        self.select(self.selected if self.selected is not None
                    and self.selected < len(self.panes) else None)

    def on_tab_click(self, notebook, _event, tab_panes):
        """Show a pane of the clicked tab in the editor, a Claude one if any."""
        def select():
            first, terms = tab_panes[notebook.get_current_page()]
            if self.selected is None or not first <= self.selected < first + len(terms):
                claude = [i for i, t in enumerate(terms) if "claude" in t["programs"]]
                self.on_select(first + (claude[0] if claude else 0))
            return False
        GLib.idle_add(select)  # after the notebook has switched
        return False

    def draw(self, node):
        if node["type"] == "Terminal":
            index = len(self.panes)
            pane = Pane(self.on_select and (lambda _b: self.on_select(index)))
            self.panes.append(pane)
            pane.set_hexpand(True)
            pane.set_vexpand(True)
            return pane
        grid = Gtk.Grid(row_homogeneous=True, column_homogeneous=True, hexpand=True, vexpand=True)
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

    def select(self, index):
        self.selected = index
        for i, pane in enumerate(self.panes):
            style = pane.get_style_context()
            (style.add_class if i == index else style.remove_class)("selected")


class Chooser(Gtk.Dialog):
    """Pick one of many, with a search box."""

    def __init__(self, parent, title, options):
        super().__init__(title=title, transient_for=parent, modal=True,
                         default_width=760, default_height=440)
        self.add_buttons("取消", Gtk.ResponseType.CANCEL, "選擇", Gtk.ResponseType.OK)
        self.set_default_response(Gtk.ResponseType.OK)
        search = Gtk.SearchEntry(placeholder_text="搜尋")
        self.list = Gtk.ListBox()
        for value, text in options:
            row = Gtk.ListBoxRow()
            row.value, row.text = value, text.lower()
            row.add(label(text, ellipsize=Pango.EllipsizeMode.END, margin=6))
            self.list.add(row)
        self.list.set_placeholder(label("沒有項目", "st-off", margin=12, visible=True))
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
        self.show_target(None)

    def show_target(self, target):
        clear(self)
        self.target = target
        if not target:
            self.add(label("點選左側的窗格即可編輯", "st-off"))
            self.show_all()
            return
        w, t, _, term = target
        self.term = term
        self.grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        self.row = 0
        self.entry("視窗名稱", w.get("name", ""), lambda v: w.update(name=v),
                   w.get("auto_name") or "未命名")
        hint = "未命名" if len(w["tabs"]) > 1 else "視窗只有一個 tab 時，Terminator 不會顯示 tab 名稱"
        self.entry("Tab 名稱", t.get("name", ""), lambda v: t.update(name=v), hint)
        self.entry("目錄", term["cwd"], lambda v: term.update(cwd=v))

        main = [p for p in PROVIDERS if p.group == "main"]
        for p in PROVIDERS:
            if p not in main:
                self.fields(p, optional=True)
        combo = Gtk.ComboBoxText(hexpand=False, halign=Gtk.Align.START)
        combo.append("", "只開 shell")
        for p in main:
            combo.append(p.key, p.label)
        current = next((p.key for p in main if p.key in term["programs"]), "")
        combo.set_active_id(current)
        combo.connect("changed", self.on_program, main)
        self.attach("還原時執行", combo)
        if current:
            self.fields(BY_KEY[current])
        elif term.get("foreground"):
            line = shlex.join(term["foreground"])
            button = Gtk.Button(label=f"使用儲存時執行的程式：{line[:80]}", halign=Gtk.Align.START)
            button.connect("clicked", lambda *_: self.set_program("command", {"line": line}))
            self.attach("", button)
        self.error = label("", "error", wrap=True)
        self.add(self.grid)
        self.add(self.error)
        self.show_all()
        self.check()

    def attach(self, text, *widgets):
        self.grid.attach(label(text, "st-off", xalign=1), 0, self.row, 1, 1)
        for i, w in enumerate(widgets):
            self.grid.attach(w, i + 1, self.row, 1, 1)
        self.row += 1

    def entry(self, text, value, setter, hint="", *extra):
        entry = Gtk.Entry(text=str(value or ""), hexpand=True, placeholder_text=hint)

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
                    programs.setdefault(key, kept)[field.key] = value
            return put

        for field in provider.fields:
            extra = []
            if field.choices:
                button = Gtk.Button(label="選擇…")
                button.connect("clicked", self.on_choose, provider, field)
                extra.append(button)
            entry = self.entry(field.label, programs.get(key, {}).get(field.key, ""),
                               setter(field), field.hint, *extra)
            if key == "claude" and field.key == "session_id":
                copy_button = Gtk.Button(label="複製")
                copy_button.connect("clicked", lambda _b, e=entry: Gtk.Clipboard.get(
                    Gdk.SELECTION_CLIPBOARD).set_text(e.get_text(), -1))
                self.grid.attach(copy_button, 3, self.row - 1, 1, 1)

    def on_choose(self, _button, provider, field):
        ctx = self.window.ctx
        if not ctx:
            return
        value = Chooser(self.window, f"選擇 {field.label}", field.choices(ctx)).choose()
        if value:
            self.set_program(provider.key, value)

    def on_program(self, combo, main):
        key = combo.get_active_id()
        self.set_program(key, {f.key: "" for f in BY_KEY[key].fields} if key else None, main)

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
            error = "目錄必須是絕對路徑"
        self.error.set_text(error or "")


class RestoreDialog(Gtk.Dialog):
    def __init__(self, parent, sources, ctx, key="manual"):
        super().__init__(title="還原工作區", transient_for=parent, modal=True,
                         default_width=780, default_height=520)
        self.sources, self.ctx = {k: s for k, _, s in sources}, ctx
        self.add_buttons("取消", Gtk.ResponseType.CANCEL, "開啟選取的視窗", Gtk.ResponseType.OK)
        area = self.get_content_area()
        area.set_border_width(10)
        area.set_spacing(8)
        area.add(label("會開啟新的 Terminator 視窗，不會關閉現有視窗。", wrap=True))
        self.combo = Gtk.ComboBoxText()
        for k, text, _ in sources:
            self.combo.append(k, text)
        area.add(self.combo)
        self.content = box(spacing=10, border_width=6)
        area.pack_start(scrolled(self.content), True, True, 0)
        self.combo.connect("changed", lambda *_: self.fill())
        self.combo.set_active_id(key if key in self.sources else sources[0][0])
        self.show_all()

    @property
    def state(self):
        return self.sources[self.combo.get_active_id()]

    def fill(self):
        clear(self.content)
        self.checks = []
        for w in restore.plan(self.state, self.ctx):
            check = Gtk.CheckButton(label=w["label"], active=True)
            check.connect("toggled", self.on_toggle)
            self.checks.append(check)
            self.content.add(check)
            for t in w["tabs"]:
                self.content.add(label(t["label"], "heading", margin_start=26))
                for step in t["terminals"]:
                    self.content.add(label(f"{restore.action(step)}\n{short(step['cwd'])}",
                                           wrap=True, margin_start=42, selectable=True,
                                           wrap_mode=Pango.WrapMode.WORD_CHAR))
                    for note in step["notes"]:
                        self.content.add(label(f"⚠ {note}", "error", wrap=True, margin_start=42))
        self.content.show_all()
        self.set_response_sensitive(Gtk.ResponseType.OK, bool(self.checks))

    def selected(self):
        return {i for i, c in enumerate(self.checks) if c.get_active()}

    def on_toggle(self, _check):
        self.set_response_sensitive(Gtk.ResponseType.OK, bool(self.selected()))


class SnapshotDialog(Gtk.Dialog):
    RESTORE = 1

    def __init__(self, parent, store, current):
        super().__init__(title="快照", transient_for=parent, modal=True,
                         default_width=860, default_height=520)
        self.store, self.current = store, current
        self.add_buttons("關閉", Gtk.ResponseType.CLOSE, "設為手動存檔", self.RESTORE)
        area = self.get_content_area()
        area.set_border_width(10)
        area.set_spacing(8)
        top = box(False)
        self.name = Gtk.Entry(hexpand=True, placeholder_text="快照名稱")
        create = Gtk.Button(label="為目前存檔建立快照")
        create.connect("clicked", self.on_create)
        self.rename = Gtk.Button(label="為選取的快照命名")
        self.rename.connect("clicked", self.on_rename)
        for w in (self.name, create, self.rename):
            top.add(w)
        area.add(top)
        self.list = Gtk.ListBox()
        self.list.set_placeholder(label("還沒有快照", "st-off", margin=12, visible=True))
        self.list.connect("row-selected", self.on_select)
        self.diff = Gtk.TextView(editable=False, monospace=True, left_margin=8, top_margin=8)
        buffer = self.diff.get_buffer()
        buffer.create_tag("add", foreground="#2e9e4f")
        buffer.create_tag("del", foreground="#d14334")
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
            content.add(label(snap.get("name") or snap.get("reason") or "快照",
                              "heading" if snap.get("name") else None,
                              ellipsize=Pango.EllipsizeMode.END))
            kind = {"auto": "自動　", "reboot": "自動　"}.get(snap.get("kind"), "")
            content.add(label(f"{kind}{when}　{len(snap['state']['windows'])} 個視窗", "dim-label"))
            row.add(content)
            self.list.add(row)
        self.list.show_all()
        self.on_select(None, None)

    def chosen(self):
        row = self.list.get_selected_row()
        return row.snap if row else None

    def on_select(self, _list, row):
        self.set_response_sensitive(self.RESTORE, bool(row))
        self.rename.set_sensitive(bool(row))
        buffer = self.diff.get_buffer()
        buffer.set_text("")
        if not row:
            return
        lines = S.diff(self.current, row.snap["state"])
        put = lambda text, *tags: buffer.insert_with_tags_by_name(buffer.get_end_iter(), text, *tags)
        put("回復後的變化（− 目前存檔，+ 快照）\n\n" if lines else "與目前存檔相同\n")
        for line in lines:
            put(line + "\n", *({"+": ["add"], "-": ["del"]}.get(line[0], [])))

    def on_create(self, _button):
        try:
            self.store.snapshot(self.name.get_text().strip() or "未命名")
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
        super().__init__(application=app, title="Workspace Dashboard",
                         default_width=1240, default_height=820)
        self.store = S.Store()
        self.ctx = None
        self.state, self.original, self.digest = None, None, None
        self.damaged = False
        self.busy = False

        self.header = Gtk.HeaderBar(title="Workspace Dashboard", show_close_button=True)
        self.set_titlebar(self.header)

        def button(text, handler, end=False, css=None):
            b = Gtk.Button(label=text)
            b.connect("clicked", lambda *_: handler())
            if css:
                b.get_style_context().add_class(css)
            (self.header.pack_end if end else self.header.pack_start)(b)
            return b
        self.save_button = button("儲存現況", self.on_save)
        self.restore_button = button("還原…", self.on_restore)
        self.snapshot_button = button("快照…", self.on_snapshots)
        self.apply_button = button("套用編輯", self.on_apply, True, "suggested-action")
        self.undo_button = button("復原編輯", self.on_undo, True)

        self.info = Gtk.InfoBar(show_close_button=True, no_show_all=True)
        self.info_label = label("", wrap=True, selectable=True, visible=True)
        self.info.get_content_area().add(self.info_label)
        self.info.connect("response", lambda bar, _r: bar.hide())
        self.hold = Gtk.InfoBar(message_type=Gtk.MessageType.WARNING, no_show_all=True)
        self.hold_label = label("", wrap=True, visible=True)
        self.hold.get_content_area().add(self.hold_label)
        self.hold.add_button("還原…", 1)
        self.hold.add_button("不需要", 2)
        self.hold.connect("response", self.on_offer)

        self.saved_view = LayoutView("還沒有手動存檔。按「儲存現況」記下目前的工作區。",
                                     self.on_select, self.on_delete)
        self.live_view = LayoutView("沒有可讀取的 Terminator 視窗")
        self.live_problems = label("", "error", wrap=True, margin=8, no_show_all=True)
        self.extra = label("", wrap=True, margin=8, selectable=True, no_show_all=True)
        live = box(spacing=0)
        for w in (self.live_problems, self.live_view, self.extra):
            live.add(w)
        columns = Gtk.Paned(position=620)
        for title, child, add in (("手動存檔（可編輯）", self.saved_view, columns.pack1),
                                  ("執行中（唯讀）", live, columns.pack2)):
            column = box(spacing=0)
            column.pack_start(label(title, "heading", margin=8), False, False, 0)
            column.pack_start(scrolled(child), True, True, 0)
            add(column, True, False)
        self.auto_label = label("", "st-off", margin=6, ellipsize=Pango.EllipsizeMode.END)
        self.editor = Editor(self)
        rows = Gtk.Paned(orientation=Gtk.Orientation.VERTICAL, position=490)
        rows.pack1(columns, True, False)
        rows.pack2(scrolled(self.editor), False, False)
        outer = box(spacing=0)
        outer.pack_start(self.hold, False, False, 0)
        outer.pack_start(self.info, False, False, 0)
        outer.pack_start(rows, True, True, 0)
        outer.pack_start(self.auto_label, False, False, 0)
        self.add(outer)
        self.connect("delete-event", self.on_close)

        self.load()
        self.show_all()
        self.stop = threading.Event()
        threading.Thread(target=self.poll, daemon=True).start()

    # --- state

    @property
    def dirty(self):
        return self.state != self.original

    def load(self):
        try:
            self.state, self.digest = self.store.load()
            self.damaged = False
        except (S.Invalid, OSError) as e:
            self.state, self.digest, self.damaged = None, self.store.digest(), True
            self.notify_user(f"無法讀取存檔：{e}。可從「快照…」回復舊版。", True)
        self.original = copy.deepcopy(self.state)
        self.saved_view.selected = None
        self.editor.show_target(None)
        self.refresh()
        self.saved_view.select(None)

    def refresh(self):
        windows = self.state["windows"] if self.state else []
        self.saved_view.update(windows, self.ctx)
        when = str((self.state or {}).get("saved_at", ""))[:19].replace("T", " ")
        self.header.set_subtitle(("● 有未套用的編輯　" if self.dirty else "")
                                 + (f"手動儲存於 {when}" if when else "尚無手動存檔"))
        for b, on in ((self.apply_button, self.dirty), (self.undo_button, self.dirty),
                      (self.restore_button, True), (self.save_button, True),
                      (self.snapshot_button, True)):
            b.set_sensitive(on and not self.busy)
        self.show_offer()

    def show_offer(self):
        state = autosave.offer(self.store)
        if state:
            when = str(state.get("saved_at", ""))[:16].replace("T", " ")
            self.hold_label.set_text(f"電腦重新開機過。重開機前最後的自動儲存是 {when}，"
                                     f"{len(state['windows'])} 個視窗。")
        self.hold.set_visible(bool(state))
        meta = autosave.read(self.store)
        if meta.get("last_run"):
            when = GLib.DateTime.new_from_unix_local(int(meta["last_run"])).format("%m/%d %H:%M")
            self.auto_label.set_text(f"背景自動儲存 {when}：{meta.get('last_result')}")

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
        self.editor.show_target(list(S.all_terminals(self.state))[index])

    def on_delete(self, number):
        """Drop a window from the save; like any edit, it has to be applied."""
        window = self.state["windows"].pop(number)
        self.saved_view.notebooks.pop(number)  # the others keep their open tab
        self.saved_view.selected = None
        self.editor.show_target(None)
        # Not now: this runs inside a signal of a button that is being replaced
        GLib.idle_add(lambda: self.edited() and False)
        self.notify_user(f"已移除視窗 {number + 1}「{S.window_label(window)}」。"
                         "按「套用編輯」寫入存檔，或按「復原編輯」取消。")

    # --- live side

    def poll(self):
        while not self.stop.is_set():
            try:
                found = capture.capture()
            except Exception as e:
                found = e
            GLib.idle_add(self.on_live, found)
            self.stop.wait(INTERVAL)

    def on_live(self, found):
        if self.stop.is_set():
            return False
        if isinstance(found, Exception):
            problems = [f"無法讀取現況：{found}"]
        else:
            self.ctx, problems = found["ctx"], found["problems"] + found["warnings"]
            self.live_view.update(found["windows"], self.ctx)
            self.show_extra()
        self.live_problems.set_text("\n".join(f"⚠ {p}" for p in problems))
        self.live_problems.set_visible(bool(problems))
        if not self.busy and self.store.digest() != self.digest:
            if self.dirty:
                self.notify_user("存檔已被其他程式更新。套用編輯時會詢問要保留哪一份。", True)
            else:
                self.load()
        self.refresh()
        return False

    def show_extra(self):
        """Programs that run now but would not come back with a restore."""
        saved = {}
        for _, _, _, term in S.all_terminals(self.state or {"windows": []}):
            for key, data in S.all_programs(term):
                if key in BY_KEY:
                    saved.setdefault(key, set()).add(BY_KEY[key].identity(data))
        lines = []
        for c in (self.ctx.data["claude"] or {}).get("live", []):
            if c["session_id"] and c["session_id"] not in saved.get("claude", ()):
                lines.append(f"Claude: {c['name'] or c['session_id']}　{short(c['cwd'] or '?')}")
        for s in ((self.ctx.data["tmux"] or {}).get("sessions") or {}).values():
            if s["name"] not in saved.get("tmux", ()):
                lines.append(f"tmux: {s['name']}")
        text = "執行中但不在存檔裡\n" + "\n".join(f"  {x}" for x in lines)
        if lines and self.extra.get_text() != text:
            self.extra.set_text(text)
        self.extra.set_visible(bool(lines))

    # --- messages

    def notify_user(self, text, problem=False):
        self.info.set_message_type(Gtk.MessageType.WARNING if problem else Gtk.MessageType.INFO)
        self.info_label.set_text(text)
        self.info.show()

    def ask(self, title, text, *buttons):
        """Index of the chosen button, or None for cancel."""
        dialog = Gtk.MessageDialog(transient_for=self, modal=True, text=title,
                                   secondary_text=text, message_type=Gtk.MessageType.QUESTION)
        dialog.add_button("取消", Gtk.ResponseType.CANCEL)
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
                self.digest = self.store.write(self.state, expected, "套用編輯")
            except S.Conflict:
                answer = self.ask("存檔已被其他程式更新", "覆蓋時，對方的版本會保留在快照裡。",
                                  "放棄我的編輯並重新載入", "用我的編輯覆蓋")
                if answer == 0:
                    self.load()
                if answer != 1:
                    return False
                expected = self.store.digest()
                continue
            except (S.Invalid, OSError, ValueError) as e:
                self.notify_user(f"沒有寫入：{e}", True)
                return False
            self.original = copy.deepcopy(self.state)
            self.refresh()
            self.notify_user("已寫入存檔，下次還原時生效。")
            return True

    def on_undo(self):
        self.load()

    def settle_edits(self):
        """Edits must be applied or dropped first. Returns whether to go on."""
        if not self.dirty:
            return True
        answer = self.ask("有未套用的編輯", "要先套用嗎？", "放棄編輯", "套用")
        if answer == 0:
            self.load()
            return True
        return answer == 1 and self.on_apply()

    def on_save(self, partial=False):
        if self.damaged:
            self.notify_user("存檔已損壞，請先從「快照…」回復，或移走 " + self.store.path, True)
            return
        if not self.settle_edits():
            return

        def done(result):
            if isinstance(result, Exception):
                self.notify_user(f"沒有儲存：{result}", True)
                return
            ok, problems, warnings = result
            if ok:
                self.load()
                self.notify_user("\n".join(["已儲存目前的工作區。"] + problems + warnings),
                                 bool(problems or warnings))
            elif problems and not partial and self.live_view.panes:
                if self.ask("有視窗讀不到", "\n".join(problems), "只儲存讀得到的部分") == 0:
                    GLib.idle_add(lambda: self.on_save(True) and False)
            else:
                self.notify_user("沒有儲存：" + "\n".join(problems), True)
        self.background(lambda: capture.save(self.store, partial), done)

    def on_restore(self, key="manual"):
        if not self.settle_edits():
            return
        sources = autosave.sources(self.store)
        if not sources:
            self.notify_user("還沒有可以還原的存檔。", True)
            return

        def show(ctx):
            if isinstance(ctx, Exception):
                self.notify_user(f"無法準備還原：{ctx}", True)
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
                self.notify_user(f"還原失敗：{result}", True)
            else:
                autosave.restored(self.store)
                self.notify_user("已開啟選取的視窗。")
        self.background(lambda: Context(procs.read_all()), show)

    def on_snapshots(self):
        if not self.settle_edits():
            return
        dialog = SnapshotDialog(self, self.store, self.state or {"windows": []})
        chosen = dialog.chosen() if dialog.run() == SnapshotDialog.RESTORE else None
        dialog.destroy()
        if not chosen:
            return
        try:
            if self.damaged:
                os.replace(self.store.path, self.store.path + ".damaged")
                self.digest = None
            self.store.write(chosen["state"], self.digest, "回復快照")
        except (S.Conflict, S.Invalid, OSError) as e:
            self.notify_user(f"沒有回復：{e}", True)
            return
        self.load()
        self.notify_user("已設為手動存檔，原本的版本也已建立快照。")

    def on_close(self, *_):
        if not self.settle_edits():
            return True
        self.stop.set()
        return False


class App(Gtk.Application):
    def __init__(self):
        # A separate state folder (used for testing) gets its own instance
        flags = Gio.ApplicationFlags.NON_UNIQUE if os.environ.get("WSDASH_STATE_DIR") \
            else Gio.ApplicationFlags.FLAGS_NONE
        super().__init__(application_id="local.workspace.Dashboard", flags=flags)

    def do_activate(self):
        window = self.get_active_window()
        if not window:
            provider = Gtk.CssProvider()
            provider.load_from_data(CSS)
            Gtk.StyleContext.add_provider_for_screen(
                Gdk.Screen.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
            window = Dashboard(self)
        window.present()


def run():
    # Closing the terminal it was started from must not end the dashboard
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    return App().run([])
