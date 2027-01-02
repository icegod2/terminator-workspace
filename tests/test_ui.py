"""Uses the dashboard the way a person does, on a screen of its own.

Everything is made up: neither the user's save nor running windows are used.
"""
import copy
import json
import os
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.dirname(HERE), HERE]
from screen import Loop, Screen  # noqa: E402
from test_tws import A, B, Ctx, claude, split, state, term, window  # noqa: E402

screen = loop = ui = Gtk = app = None


def setUpModule():
    global screen, loop, ui, Gtk, app
    screen = Screen.open()
    if not screen:
        raise unittest.SkipTest("介面測試需要 xvfb 與 libxtst6（sudo apt install xvfb），"
                                "或設定 TWS_TEST_VISIBLE=1 以 Xephyr 顯示在畫面上")
    unittest.addModuleCleanup(screen.close)
    env = mock.patch.dict(os.environ, DISPLAY=screen.name, GDK_BACKEND="x11", GTK_IM_MODULE="gtk-im-context-simple",
                          NO_AT_BRIDGE="1")
    env.start()
    unittest.addModuleCleanup(env.stop)
    from tws import ui as module
    ui, Gtk = module, module.Gtk
    shown = module.Gdk.Display.get_default()
    if not shown or shown.get_name() != screen.name:  # never open test windows on the real desktop
        raise RuntimeError(f"GTK is connected to {shown and shown.get_name()}, not to {screen.name}")
    Gtk.Settings.get_default().set_property("gtk-enable-animations", False)
    loop = Loop()
    unittest.addModuleCleanup(loop.stop)
    # Only one per process can be registered; every test gets its own window
    with mock.patch.dict(os.environ, TWS_STATE_DIR="/nonexistent"):
        app = ui.App()
    loop.call(lambda: app.register(None))


def tmux(name):
    return {"tmux": {"session": name}}


class FakeDesktop:
    """Writes down what is asked of the desktop."""

    def __init__(self, asked):
        self.asked = asked

    def find(self, place):
        return place["xid"]

    def bring(self, xid, done):
        self.asked.append(("bring", xid))
        done(None)

    def enter(self):
        self.asked.append("enter")

    def accompany(self):
        pass

    own = None

    def show(self, xid):
        self.asked.append(("show", xid))
        return True

    def leave(self, own=True):
        self.asked.append("leave" if own else "close")


class FakeIcons:
    """Stands in for the library, so that nothing appears in the real top bar."""

    class IndicatorCategory:
        APPLICATION_STATUS = 0

    class IndicatorStatus:
        ACTIVE, PASSIVE = "active", "passive"

    class Indicator:
        menu = status = None

        @classmethod
        def new(cls, *_):
            return cls()

        def set_title(self, _title):
            pass

        def set_secondary_activate_target(self, _item):
            pass

        def set_menu(self, menu):
            self.menu = menu

        def set_status(self, status):
            self.status = status


class Dashboard(unittest.TestCase):
    """Three saved windows; two other ones are running."""

    saved = state(
        window(split(term(claude=claude()), term(), "VPaned"), name="one"),
        window(term(**tmux("s1")), term(), term(), name="two", tabs=["t1", "t2", "t3"]),
        window(term(), name="three", tabs=["only"]))
    running = [window(term(**tmux("new")), term(claude=claude(B)), name="live", tabs=["l1", "l2"]),
               window(split(term(claude=claude()), term(), "VPaned"))]

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "state", "current.json")
        self.live, self.partial = copy.deepcopy(self.running), set()
        self.background, self.asked = [term(**tmux("behind"))], []
        self.ctx = Ctx(sessions=["new", "s1"], live=[
            {"session_id": B, "status": "busy", "name": "B", "cwd": "/tmp", "pid": 1, "tty": None}])

        def capture():
            return {"windows": copy.deepcopy(self.live), "keys": list(range(len(self.live))),
                    "places": [{"terminator": 1, "xid": 100 + i, "position": [0, 0], "size": [1, 1],
                                "shells": [1000 * (i + 1) + n for n, _ in enumerate(
                                    ui.S.all_terminals({"windows": [w]}))]}
                               for i, w in enumerate(self.live)],
                    "partial": set(self.partial), "problems": [], "warnings": [], "ctx": self.ctx}
        for patch in (mock.patch.dict(os.environ, TWS_STATE_DIR=os.path.dirname(self.path),
                                      TWS_RUNTIME_DIR=folder.name, CLAUDE_CONFIG_DIR=folder.name,
                                      TMUX_TMPDIR=folder.name),
                      mock.patch.object(ui.capture, "capture", capture),
                      mock.patch.object(ui.capture, "unattached", lambda _ctx: copy.deepcopy(self.background)),
                      mock.patch.object(ui.desktop, "unavailable", lambda: ""),
                      mock.patch.object(ui.desktop, "Desktop", lambda window: FakeDesktop(self.asked)),
                      mock.patch.object(ui, "Context", lambda _procs: self.ctx),
                      mock.patch.object(ui.tray, "library", lambda: self.icons),
                      mock.patch.object(ui.tray, "watch", lambda changed: changed(True)),
                      mock.patch.object(ui, "HIDDEN_INTERVAL", 0.15),
                      mock.patch.object(ui, "INTERVAL", 0.15)):
            patch.start()
            self.addCleanup(patch.stop)
        if self.saved:
            ui.S.Store().write(copy.deepcopy(self.saved), None, "x")
        screen.move((1, 899))
        self.window = loop.call(self.start)
        self.addCleanup(loop.call, self.end)
        self.addCleanup(self.until, lambda: not self.window.busy, "work in the background ends")
        self.left, self.right = self.window.saved_view, self.window.live_view
        self.until(lambda: len(self.right.cards) == len(self.live), "running windows are shown")
        for view in (self.left, self.right):  # each starts folded, which most tests have no use for
            self.assertFalse(loop.call(lambda: any(n.get_visible() for n in view.notebooks)))
            if view.keys:
                loop.call(lambda: view.on_fold_all(None))
        self.drawn(self.window)

    icons = None  # most tests have no top bar

    def start(self):
        app.tray = None
        app.activate()
        return app.get_active_window()

    def end(self):
        self.window.stop.set()
        for w in Gtk.Window.list_toplevels():
            if isinstance(w, Gtk.Dialog):
                w.response(Gtk.ResponseType.CANCEL)
        self.window.destroy()

    # --- looking

    def until(self, condition, what, seconds=5):
        end = time.time() + seconds
        while not loop.call(condition):
            if time.time() > end:
                self.fail(f"waited in vain: {what}")
            time.sleep(0.02)

    def becomes(self, want, look):
        end = time.time() + 5
        while (got := loop.call(look)) != want and time.time() < end:
            time.sleep(0.02)
        self.assertEqual(got, want, "message shown: " + loop.call(self.window.info_label.get_text))

    def stays(self, look, seconds=0.5):
        before = loop.call(look)
        time.sleep(seconds)
        self.assertEqual(loop.call(look), before)
        return before

    def outline(self, windows=None):
        windows = self.window.state["windows"] if windows is None else windows
        return [(w.get("name"), [t.get("name") for t in w["tabs"]]) for w in windows]

    def disk(self):
        with open(self.path, encoding="utf-8") as f:
            return json.load(f)["windows"]

    def dialog(self, kind, what="a dialog opens"):
        def find():
            return next((w for w in Gtk.Window.list_toplevels()
                         if isinstance(w, kind) and w.get_mapped()), None)
        self.until(find, what)
        found = loop.call(find)
        self.drawn(found)
        return found

    def drawn(self, window):
        """Wait until a window really is on the screen and not only asked for,
        or a click may still go to what was there before."""
        done = []

        def ask():
            window.connect("draw", lambda *_: done.append(1) and False)
            window.queue_draw()
        loop.call(ask)
        self.until(lambda: done, "the window is drawn")

    def closed(self, dialog):
        self.until(lambda: dialog not in Gtk.Window.list_toplevels() or not dialog.get_mapped(),
                   "the dialog closes")

    def widget(self, parent, **wanted):
        """The widget below parent with these properties, such as label="…"."""
        def walk(w):
            yield w
            if isinstance(w, Gtk.Container):
                for c in w.get_children():
                    yield from walk(c)
            if isinstance(w, Gtk.Notebook) and w.get_action_widget(Gtk.PackType.END):
                yield w.get_action_widget(Gtk.PackType.END)

        def fits(w):
            return w.get_mapped() and all(
                w.find_property(k.replace("_", "-")) and w.get_property(k.replace("_", "-")) == v
                for k, v in wanted.items())
        find = lambda: next((w for w in walk(parent) if fits(w)), None)
        self.until(find, f"there is {wanted}")
        return loop.call(find)

    # --- doing

    def place(self, widget, dx=None, dy=None):
        """Where a point of a widget is on the screen; its middle if not said."""
        def find():
            top = widget.get_toplevel()
            x, y = widget.translate_coordinates(top, 0, 0)
            _, ox, oy = top.get_window().get_origin()
            return (ox + x + (widget.get_allocated_width() / 2 if dx is None else dx),
                    oy + y + (widget.get_allocated_height() / 2 if dy is None else dy))
        self.until(lambda: widget.get_mapped() and widget.is_sensitive(), "the widget can be used")
        # Changes of the layout are carried out a little later
        last = None
        while (now := loop.call(find)) != last:
            last = now
            time.sleep(0.05)
        return now

    def click(self, widget, times=1, **at):
        screen.click(self.place(widget, **at), times)

    def press(self, text, parent=None):
        self.click(self.widget(parent or self.window, label=text))

    def tip(self, text, parent=None):
        return self.widget(parent or self.window, tooltip_text=text)

    def fold(self, number, view=None):
        return loop.call(lambda: (view or self.left).card(number).get_children()[0].get_children()[0])

    def tab(self, number, tab, view=None):
        def find():
            notebook = (view or self.left).notebooks[number]
            return notebook.get_tab_label(notebook.get_nth_page(tab))
        return loop.call(find)

    def drag(self, widget, end, **at):
        start = self.place(widget, **at)
        column = loop.call(lambda: self.left.get_ancestor(Gtk.ScrolledWindow).get_parent())
        x, y = self.place(column, 0, 0)
        screen.carry(start, end)
        if end[0] < x + loop.call(column.get_allocated_width):
            # GTK gives up if the button is released before it has caught up
            self.until(lambda: self.window.drag_place and abs(x + self.window.drag_place[1] - end[0]) < 2
                       and abs(y + self.window.drag_place[2] - end[1]) < 2, "the drag arrives")
        time.sleep(0.15)
        screen.button(False)

    def empty_place(self):
        """On the left, but not on a window, however far it is scrolled."""
        return self.place(self.widget(self.window, label="手動存檔（可編輯）"))


class Editing(Dashboard):
    def test_click_selects_and_double_click_opens_the_settings(self):
        pane = self.left.panes[1]
        self.click(pane)
        self.becomes(1, lambda: self.left.selected)
        time.sleep(0.5)  # or this would be the second half of a double click
        self.click(pane, 2)
        dialog = self.dialog(ui.SettingsDialog)
        self.assertEqual(loop.call(dialog.combo.get_active), 1)
        directory = self.widget(dialog, text="/tmp")
        self.click(directory, 3)
        screen.key("slash")
        screen.type("usr")
        self.press("儲存", dialog)
        self.closed(dialog)
        self.assertEqual(self.disk()[0]["tabs"][0]["layout"]["children"][1]["cwd"], "/usr")
        self.becomes(False, lambda: self.window.dirty)

    def test_double_click_on_a_tab_then_name_and_enter(self):
        self.click(self.tab(1, 1), 2, dx=8)
        dialog = self.dialog(ui.SettingsDialog)
        self.until(lambda: dialog.get_focus() is dialog.editor.names[id(dialog.targets[0][1])], "the name has the focus")
        screen.type("renamed")
        screen.key("Return")
        self.closed(dialog)
        self.assertEqual(self.outline(self.disk())[1], ("two", ["t1", "renamed", "t3"]))

    def test_escape_asks_before_edits_are_lost(self):
        self.click(self.tab(1, 1), 2, dx=8)
        dialog = self.dialog(ui.SettingsDialog)
        screen.type("x")
        self.until(lambda: dialog.changed, "typing arrives")
        screen.key("Escape")
        question = self.dialog(Gtk.MessageDialog)
        self.press("取消", question)
        self.closed(question)
        self.assertTrue(loop.call(dialog.get_mapped))
        self.press("取消", dialog)
        self.closed(dialog)
        self.assertEqual(self.outline(self.disk())[1][1], ["t1", "t2", "t3"])
        self.assertFalse(loop.call(lambda: self.window.dirty))

    def test_several_commands(self):
        self.click(self.left.panes[1], 2)
        dialog = self.dialog(ui.SettingsDialog)
        loop.call(lambda: self.find_program(dialog).set_active_id("command"))
        self.until(lambda: not dialog.save.get_sensitive(), "nothing to save without a command")
        lines = lambda: dialog.targets[1][3]["programs"]["command"]["lines"]
        self.becomes([""], lines)
        self.click(self.widget(dialog, placeholder_text="例如 npm run dev；不會自己結束的指令請放最後"))
        for text in ("one", "two", "three"):
            screen.type(text)
            time.sleep(0.1)
            screen.key("Return")
            time.sleep(0.2)
        self.becomes(["one", "two", "three", ""], lines)

        def tool(row, number):
            name = self.widget(dialog, label=f"指令 {row}")
            at = loop.call(lambda: dialog.editor.grid.child_get_property(name, "top-attach"))
            return loop.call(lambda: dialog.editor.grid.get_child_at(2, at).get_children()[number])
        self.click(tool(3, 0))  # up
        self.becomes(["one", "three", "two", ""], lines)
        self.click(tool(1, 1))  # down
        self.becomes(["three", "one", "two", ""], lines)
        self.click(tool(2, 2))  # delete
        self.becomes(["three", "two", ""], lines)
        self.press("儲存", dialog)
        self.closed(dialog)
        saved = self.disk()[0]["tabs"][0]["layout"]["children"][1]["programs"]
        self.assertEqual(saved, {"command": {"lines": ["three", "two", ""]}})

    def find_program(self, dialog):
        grid = dialog.editor.grid
        return next(w for w in grid.get_children() if isinstance(w, Gtk.ComboBoxText))

    def test_rename_a_window_in_place(self):
        name = lambda: self.window.state["windows"][1]["name"]
        self.click(self.left.titles[1], 2)
        screen.type("abc")
        self.becomes("abc", name)
        screen.key("Escape")
        self.becomes("two", name)
        self.click(self.tip("修改視窗名稱", self.left.card(1)))
        screen.type("new name")
        self.becomes("new name", name)
        time.sleep(0.5)  # updates of the running side must not end it
        screen.type("r")
        screen.key("Return")
        self.becomes("new namer", name)
        self.assertEqual(self.disk()[1]["name"], "two")
        self.press("套用編輯")
        self.until(lambda: self.disk()[1]["name"] == "new namer", "it is written")


class Windows(Dashboard):
    def folded(self):
        return [not n.get_visible() for n in self.left.notebooks]

    def test_folding(self):
        self.click(self.left.titles[1])
        self.assertEqual(loop.call(self.folded), [False] * 3)  # might be a double click
        self.becomes([False, True, False], self.folded)
        self.click(self.fold(0), dx=12)
        self.becomes([True, True, False], self.folded)
        self.stays(self.folded)
        self.click(self.tip("從手動存檔刪除這個視窗（不會關閉執行中的視窗）", self.left.card(0)))
        self.becomes([True, False], self.folded)
        self.press("復原編輯")
        self.becomes([True, True, False], self.folded)
        self.click(self.left.fold_all)
        self.becomes([True] * 3, self.folded)
        self.click(self.left.fold_all)
        self.becomes([False] * 3, self.folded)
        self.assertFalse(loop.call(lambda: self.window.dirty))

    def test_tabs_are_added_and_deleted(self):
        self.click(self.tip("在存檔的這個視窗新增 tab", self.left.card(1)))
        self.becomes(4, lambda: len(self.left.tab_widgets[1]))
        self.until(lambda: self.left.tab_widgets[1][3][1].get_mapped(), "the name can be typed")
        screen.type("fresh")
        screen.key("Return")
        self.becomes(("two", ["t1", "t2", "t3", "fresh"]), lambda: self.outline()[1])
        delete = "從手動存檔刪除這個 tab（不會關閉執行中的 tab）"
        self.click(self.tip(delete, self.tab(1, 0)))
        self.becomes(["t2", "t3", "fresh"], lambda: self.outline()[1][1])
        self.becomes(2, lambda: self.left.notebooks[1].get_current_page())
        loop.call(lambda: self.left.on_fold(0))  # or it is out of sight
        self.click(self.tip(delete, self.tab(2, 0)))  # the only one takes the window along
        self.becomes(["one", "two"], lambda: [n for n, _ in self.outline()])
        self.press("復原編輯")
        self.becomes(self.outline(self.saved["windows"]), self.outline)
        self.click(self.tip(delete, self.tab(1, 2)))
        self.becomes(["t1", "t2"], lambda: self.outline()[1][1])
        self.press("套用編輯")
        self.until(lambda: self.outline(self.disk())[1][1] == ["t1", "t2"], "it is written")

    def test_delete_a_window(self):
        self.click(self.tip("從手動存檔刪除這個視窗（不會關閉執行中的視窗）", self.left.card(0)))
        self.becomes(["two", "three"], lambda: [n for n, _ in self.outline()])
        self.assertEqual(len(self.disk()), 3)
        self.press("套用編輯")
        self.until(lambda: len(self.disk()) == 2, "it is written")

    def test_change_from_outside(self):
        other = copy.deepcopy(self.saved)
        other["windows"][0]["name"] = "outside"
        ui.S.Store().write(other, ui.S.Store().digest(), "x")
        self.becomes("outside", lambda: self.left.titles[0].get_text())
        self.click(self.tip("從手動存檔刪除這個視窗（不會關閉執行中的視窗）", self.left.card(2)))
        self.becomes(2, lambda: len(self.outline()))
        other["windows"][0]["name"] = "again"
        ui.S.Store().write(other, ui.S.Store().digest(), "x")
        self.stays(lambda: len(self.outline()))
        self.press("套用編輯")
        self.press("用我的編輯覆蓋", self.dialog(Gtk.MessageDialog))
        self.until(lambda: self.outline(self.disk())[0][0] == "outside", "mine is written")
        self.assertEqual(len(self.disk()), 2)


class Splitting(Dashboard):
    def choose(self, pane, text):
        screen.click(self.place(pane), number=3)
        self.until(lambda: self.left.menu and self.left.menu.get_mapped(), "the menu opens")
        menu = self.left.menu
        self.click(self.widget(menu, label=text))
        self.until(lambda: not menu.get_mapped(), "the menu closes")

    def shape(self, window, tab=0):
        return self.left.shape(self.window.state["windows"][window]["tabs"][tab]["layout"])

    def test_split_and_delete(self):
        self.choose(self.left.panes[1], "左右分割")
        self.becomes(["VPaned", 0.5, ["T", ["HPaned", 0.5, ["T", "T"]]]], lambda: self.shape(0))
        self.becomes(2, lambda: self.left.selected)
        # Drawn where it will be: beside the other one
        (x1, y1), (x2, y2) = self.place(self.left.panes[1]), self.place(self.left.panes[2])
        self.assertEqual(y1, y2)
        self.assertLess(x1, x2)
        self.choose(self.left.panes[2], "上下分割")
        self.becomes(["HPaned", 0.5, ["T", ["VPaned", 0.5, ["T", "T"]]]], lambda: self.shape(0)[2][1])
        self.choose(self.left.panes[0], "刪除這個窗格")  # the one with Claude
        self.becomes(["HPaned", 0.5, ["T", ["VPaned", 0.5, ["T", "T"]]]], lambda: self.shape(0))
        self.press("套用編輯")
        self.until(lambda: self.disk()[0]["tabs"][0]["layout"]["type"] == "HPaned", "it is written")

    def test_only_pane_of_a_tab(self):
        self.choose(self.left.panes[2], "刪除這個 tab")
        self.becomes(["t2", "t3"], lambda: self.outline()[1][1])
        self.press("復原編輯")
        self.becomes(3, lambda: len(self.outline()[1][1]))
        loop.call(lambda: self.left.on_fold(0))
        self.choose(self.left.panes[-1], "刪除這個視窗")
        self.becomes(["one", "two"], lambda: [n for n, _ in self.outline()])

    def test_edit_from_the_menu_and_none_on_the_right(self):
        screen.click(self.place(self.right.panes[0]), number=3)
        time.sleep(0.3)
        self.assertIsNone(self.right.menu)
        self.choose(self.left.panes[1], "編輯…")
        self.assertEqual(loop.call(self.dialog(ui.SettingsDialog).combo.get_active), 1)


class Working(Dashboard):
    def setUp(self):
        super().setUp()
        self.shows, self.answer = [], True

        def show(terminator, shell):
            self.shows.append((terminator, shell))
            return self.answer
        patch = mock.patch.object(ui.capture, "show", show)
        patch.start()
        self.addCleanup(patch.stop)
        self.list = self.window.work

    def enter(self, unfold=True):
        self.press("工作模式")
        self.until(lambda: self.list.get_mapped(), "the list is shown")
        if unfold:  # it starts folded, which most tests have no use for
            loop.call(lambda: self.list.on_fold_all(None))

    def selected(self):
        return [k for k, p in self.list.panes.items() if p.get_style_context().has_class("selected")]

    def test_pick_panes_and_windows(self):
        self.enter()
        self.assertEqual(self.asked, ["enter"])
        self.assertFalse(loop.call(self.window.save_button.get_mapped))
        self.click(self.list.panes[1001])
        self.becomes(["enter", ("bring", 100)], lambda: self.asked)
        self.becomes([(1, 1001)], lambda: self.shows)
        self.becomes([1001], self.selected)
        self.click(self.list.cards[1][2])  # a window by its name: its tab stays
        self.becomes(("bring", 101), lambda: self.asked[-1])
        self.becomes([], self.selected)
        self.assertEqual(len(self.shows), 1)
        self.assertTrue(loop.call(lambda: self.list.cards[1][0].get_style_context().has_class("current")))
        self.press("備份模式")
        self.becomes("leave", lambda: self.asked[-1])
        self.becomes(True, self.left.get_mapped)
        self.assertTrue(loop.call(self.window.save_button.get_mapped))

    def test_line_of_tools_belongs_to_the_backup_mode(self):
        w = self.window
        shown = lambda: {b.get_mapped() for b in (w.save_button, w.restore_button, w.snapshot_button,
                                                  w.apply_button, w.undo_button)}
        self.becomes({True}, shown)
        self.assertIs(loop.call(w.get_focus), w.backup_mode)  # Enter must not save
        self.assertGreater(self.place(w.save_button)[1], self.place(w.backup_mode)[1] + 20)
        self.enter()
        self.becomes({False}, shown)
        self.press("備份模式")
        self.becomes({True}, shown)

    def test_edits_are_kept(self):
        self.click(self.tip("從手動存檔刪除這個 tab（不會關閉執行中的 tab）", self.tab(1, 0)))
        self.becomes(True, lambda: self.window.dirty)
        self.enter()
        self.becomes("● 未套用", self.window.header.get_custom_title().get_text)
        self.assertEqual(loop.call(self.window.get_title), "Terminator Workspace")
        time.sleep(0.4)
        self.press("備份模式")
        self.becomes(["t2", "t3"], lambda: self.outline()[1][1])
        self.press("套用編輯")
        self.until(lambda: len(self.disk()[1]["tabs"]) == 2, "it is written")

    def test_old_plugin_and_missing_pane(self):
        self.enter()
        self.answer = None
        self.click(self.list.panes[1000])
        self.until(lambda: "外掛是舊版" in self.window.info_label.get_text(), "it says what to do")
        self.answer = False
        self.click(self.list.panes[1001])
        self.until(lambda: "沒有找到這個窗格" in self.window.info_label.get_text(), "it says so")

    def test_starts_folded(self):
        self.enter(unfold=False)
        content = lambda: [c[3].get_visible() for c in self.list.cards.values()]
        self.becomes([False] * 3, content)
        self.click(self.list.cards[1][2])  # the name still brings the window
        self.becomes(("bring", 101), lambda: self.asked[-1])
        self.click(self.list.cards[0][1])
        self.becomes([True, False, False], content)
        self.live.append(window(term(), name="new one"))
        self.becomes([True, False, False, False], content)  # so does a new one
        self.press("全部收合", self.list.fold_all)
        self.becomes([False] * 4, content)

    def test_folding_outlasts_changes(self):
        self.enter()
        self.click(self.list.cards[0][1])
        content = lambda: [c[3].get_visible() for c in self.list.cards.values()]
        self.becomes([False, True, True], content)
        before = self.list.panes[2000]
        self.live[1]["auto_name"] = "another title"
        self.becomes("another title", self.list.cards[1][2].get_child().get_text)
        self.assertIs(self.list.panes[2000], before)
        self.press("全部收合", self.list.fold_all)
        self.becomes([False] * 3, content)
        self.background = []
        self.becomes([False] * 2, content)
        self.press("全部展開", self.list.fold_all)
        self.becomes([True] * 2, content)
        self.click(self.list.cards[0][1])
        self.becomes("全部收合", self.list.fold_all.get_label)

    def test_session_in_the_background(self):
        self.ctx.data["tmux"]["sessions"]["$9"] = {"name": "behind"}
        planned = []

        def launch(plan):
            planned.extend(plan)
            self.live.append(window(term(**tmux("behind")), name="behind"))
            self.background = []
            return 1
        with mock.patch.object(ui.restore, "launch", launch):
            # The fake Terminator has one process, so look for the new one only
            loop.call(lambda: setattr(self.window, "show_opened", lambda: None))
            self.enter()
            self.click(self.list.panes["behind"])
            self.until(lambda: planned, "a window is opened")
        step = planned[0]["tabs"][0]["terminals"][0]
        self.assertEqual((step["tmux"], step["attach"], step["run"]), ("behind", True, None))
        self.until(lambda: 2 in self.list.cards, "the window is listed")
        loop.call(lambda: delattr(self.window, "show_opened"))
        self.window.waiting = 1, ui.GLib.get_monotonic_time() + 10 ** 7
        self.until(lambda: self.window.waiting is None, "the new window is found")
        self.assertEqual(self.asked[-1][0], "bring")

    def test_window_on_wayland(self):
        self.enter()
        loop.call(lambda: self.window.places[0].update(xid=None))
        with mock.patch.dict(os.environ, WAYLAND_DISPLAY="wayland-0"):
            loop.call(lambda: self.window.on_work(0))
        self.assertIn("以 Wayland 方式執行", loop.call(self.window.info_label.get_text))
        self.assertNotIn(("bring", None), self.asked)

    def test_session_that_ended(self):
        self.enter()
        self.click(self.list.panes["behind"])
        self.until(lambda: "已經結束" in self.window.info_label.get_text(), "it says so")

    def test_closing_puts_windows_back(self):
        self.enter()
        loop.call(self.window.close)
        self.until(lambda: self.asked[-1] == "close", "windows are put back")


class Preferences(Dashboard):
    def setUp(self):
        super().setUp()
        self.addCleanup(self.defaults)

    def defaults(self):
        ui.settings.values.update(ui.settings.DEFAULTS)
        ui.settings._use()
        loop.call(app.paint)

    def choose_language(self, key):
        before = self.window
        self.click(before.settings_button)
        self.click(self.dialog(ui.PreferencesDialog).languages[key])
        self.until(lambda: app.get_active_window() not in (None, before)
                   and isinstance(app.get_active_window(), ui.Dashboard), "there is a new window")
        self.window = loop.call(app.get_active_window)
        self.left, self.right = self.window.saved_view, self.window.live_view
        self.until(lambda: len(self.right.cards) == len(self.live), "running windows are shown")
        self.assertTrue(before.stop.is_set())

    def test_colors_and_about(self):
        self.click(self.window.settings_button)
        dialog = self.dialog(ui.PreferencesDialog)
        self.widget(dialog, label="版本 " + ui.__version__)
        color = lambda: self.left.titles[0].get_style_context().get_color(Gtk.StateFlags.NORMAL).to_string()
        before = loop.call(color)
        self.click(dialog.themes["gruvbox"])
        self.becomes("rgb(254,128,25)", color)  # at once, behind the dialog
        self.assertNotEqual(before, "rgb(254,128,25)")
        self.press("關閉", dialog)
        self.closed(dialog)
        with open(os.path.join(os.path.dirname(self.path), "settings.json")) as f:
            self.assertEqual(json.load(f), {"language": "zh", "theme": "gruvbox", "tray": True})

    def test_language_keeps_edits(self):
        self.click(self.tip("從手動存檔刪除這個視窗（不會關閉執行中的視窗）", self.left.card(0)))
        self.becomes(2, lambda: len(self.left.cards))  # drawn again a little after the click
        loop.call(lambda: self.left.on_fold(0))
        self.choose_language("en")
        self.becomes([False, True], lambda: [n.get_visible() for n in self.left.notebooks])
        self.becomes(["two", "three"], lambda: [n for n, _ in self.outline()])
        self.assertEqual(len(self.disk()), 3)
        self.press("Apply edits")
        self.until(lambda: len(self.disk()) == 2, "it is written")
        self.choose_language("zh")
        self.widget(self.window, label="套用編輯")

    def test_language_in_the_work_mode(self):
        self.press("工作模式")
        self.until(self.window.work.get_mapped, "the list is shown")
        self.click(self.window.work.cards[1][2])
        self.becomes(("bring", 101), lambda: self.asked[-1])
        narrow = loop.call(lambda: self.window.get_preferred_width()[0])
        self.choose_language("en")
        self.becomes(["enter", ("bring", 101), "close", "enter", ("bring", 101)], lambda: self.asked)
        self.until(self.window.work.get_mapped, "the list is shown again")
        self.widget(self.window, label="Background tmux")
        self.assertLessEqual(narrow, ui.desktop.WIDTH)  # or it would cover a part of the window beside it
        self.assertLessEqual(loop.call(lambda: self.window.get_preferred_width()[0]), ui.desktop.WIDTH)


class TopBar(Dashboard):
    icons = FakeIcons

    def setUp(self):
        super().setUp()
        self.addCleanup(ui.settings.values.update, ui.settings.DEFAULTS)

    def items(self):
        return {i.get_label(): i for i in app.tray.icon.menu.get_children() if i.get_label()}

    def choose(self, text):
        self.until(lambda: text in self.items(), "it is in the menu")
        loop.call(lambda: self.items()[text].activate())

    def hide(self):
        loop.call(self.window.close)
        self.until(lambda: not self.window.get_mapped(), "the window is hidden")

    def test_close_and_open(self):
        size = loop.call(self.window.get_size)
        self.hide()
        self.assertFalse(self.window.stop.is_set())
        self.live.append(window(term(), name="new one"))
        with mock.patch.object(ui.capture, "focus") as focus:
            self.choose("new one")  # it is still kept up to date
            self.becomes(("show", 102), lambda: self.asked and self.asked[-1])
            self.until(lambda: focus.called, "a terminal in it gets the keyboard")
        self.assertEqual(focus.call_args.args, (1, 102))
        self.assertFalse(loop.call(self.window.get_mapped))
        self.choose("開啟 dashboard")
        self.until(self.window.get_mapped, "the window is back")
        self.becomes(tuple(size), lambda: tuple(self.window.get_size()))

    def test_menu_is_only_replaced_if_it_changed(self):
        self.until(lambda: "live" in self.items(), "the windows are listed")
        before = app.tray.icon.menu
        time.sleep(0.5)
        self.assertIs(app.tray.icon.menu, before)

    def test_work_mode(self):
        self.hide()
        self.choose("工作模式")
        self.until(lambda: "enter" in self.asked, "the work mode is on")
        self.choose("live")
        self.becomes(("bring", 100), lambda: self.asked[-1])
        self.hide()
        self.assertEqual(self.asked[-1], "leave")  # the windows are put back
        self.assertTrue(loop.call(self.window.backup_mode.get_active))

    def test_save_from_the_menu(self):
        self.hide()
        self.choose("儲存現況…")
        dialog = self.dialog(ui.SaveDialog)
        self.choose("結束")  # not before the question is answered
        time.sleep(0.3)
        self.assertFalse(self.window.stop.is_set())
        self.press("取消", dialog)
        self.closed(dialog)

    def test_quit_asks_about_edits(self):
        self.click(self.tip("從手動存檔刪除這個視窗（不會關閉執行中的視窗）", self.left.card(0)))
        self.until(lambda: self.window.dirty, "it is edited")
        self.choose("結束")
        self.press("取消", self.dialog(Gtk.MessageDialog))
        time.sleep(0.2)
        self.assertFalse(self.window.stop.is_set())
        self.choose("結束")
        self.press("放棄編輯", self.dialog(Gtk.MessageDialog))
        self.until(self.window.stop.is_set, "it ends")
        self.assertEqual(len(self.disk()), 3)

    def test_without_icon_closing_ends_it(self):
        self.click(self.window.settings_button)
        dialog = self.dialog(ui.PreferencesDialog)
        self.click(dialog.tray)
        self.becomes("passive", lambda: app.tray.icon.status)
        self.press("關閉", dialog)
        self.closed(dialog)
        loop.call(self.window.close)
        self.until(self.window.stop.is_set, "it ends")

    def test_the_desktop_shows_no_icons(self):
        loop.call(lambda: app.tray.on_watch(False))
        loop.call(self.window.close)
        self.until(self.window.stop.is_set, "it ends")

    def start_hidden(self):
        loop.call(self.end)
        self.until(lambda: not app.get_windows(), "the other one is gone")
        app.wait = 300
        self.window = loop.call(lambda: self.start() or app.dashboard())

    def test_start_with_the_icon_only(self):
        self.start_hidden()
        time.sleep(0.6)
        self.assertFalse(loop.call(self.window.get_mapped))
        loop.call(app.activate)  # as by running tws once more
        self.until(self.window.get_mapped, "the window opens")
        self.hide()
        self.choose("開啟 dashboard")
        self.until(self.window.get_mapped, "the window opens")

    def test_start_where_no_icons_are_shown(self):
        with mock.patch.object(ui.tray, "watch", lambda _changed: None):
            self.start_hidden()
            self.assertFalse(loop.call(self.window.get_mapped))
            self.until(self.window.get_mapped, "the window opens after all")


class Dragging(Dashboard):
    def names(self):
        return [n for n, _ in self.outline()]

    def test_window(self):
        for part, at in ((self.right.panes[0], {}), (self.fold(0, self.right), {})):
            self.drag(part, self.empty_place(), **at)
            self.becomes(["one", "two", "three", "live"], self.names)
            self.press("復原編輯")
            self.becomes(3, lambda: len(self.names()))
        self.drag(self.right.panes[0], self.place(self.right.panes[2]))
        self.assertEqual(len(self.stays(self.names)), 3)

    def test_known_window(self):
        pane = self.right.panes[2]  # of the window with the same Claude session as "one"
        self.drag(pane, self.place(self.left.card(1)))
        self.press("取消", self.dialog(Gtk.MessageDialog))
        self.assertEqual(len(self.stays(self.names)), 3)
        self.live[1]["tabs"][0]["layout"]["ratio"] = 0.7
        self.until(lambda: self.right.windows[1]["tabs"][0]["layout"]["ratio"] == 0.7, "it is updated")
        self.drag(self.right.panes[2], self.place(self.left.card(1)))
        self.press("取代", self.dialog(Gtk.MessageDialog))
        self.becomes(0.7, lambda: self.window.state["windows"][0]["tabs"][0]["layout"]["ratio"])
        self.assertEqual(loop.call(self.names), ["one", "two", "three"])

    def test_window_that_cannot_be_read(self):
        self.partial.add(0)
        self.until(lambda: self.window.partial, "it is known")
        self.drag(self.right.panes[0], self.empty_place())
        self.until(lambda: "放大中" in self.window.info_label.get_text(), "the reason is shown")
        self.assertEqual(len(loop.call(self.names)), 3)

    def test_tab(self):
        target = self.place(self.left.card(1))
        screen.carry(self.place(self.tab(0, 1, self.right)), target)
        marked = lambda: [self.left.card(n).get_style_context().has_class("drop-target")
                          for n in range(len(self.left.cards))]
        self.becomes([False, True, False], marked)
        screen.button(False)
        self.becomes(["t1", "t2", "t3", "l2"], lambda: self.outline()[1][1])
        self.becomes([False] * 3, marked)
        self.becomes(3, lambda: self.left.notebooks[1].get_current_page())
        self.drag(self.tab(0, 1, self.right), self.place(self.left.card(0)))
        self.press("移到這裡", self.dialog(Gtk.MessageDialog))
        self.becomes([("one", ["", "l2"]), ("two", ["t1", "t2", "t3"]), ("three", ["only"])], self.outline)

    def test_tab_beside_the_windows(self):
        self.drag(self.tab(0, 0, self.right), self.empty_place())
        self.becomes(("", ["l1"]), lambda: self.outline()[-1])

    def test_click_on_a_running_tab_still_shows_it(self):
        self.click(self.tab(0, 1, self.right))
        self.becomes(1, self.right.notebooks[0].get_current_page)
        self.assertEqual(len(loop.call(self.names)), 3)


class ManyWindows(Dashboard):
    saved = state(*[window(term(), name=f"w{i}", tabs=["x"]) for i in range(8)])

    def test_drag_scrolls_at_the_edges(self):
        scroller = self.left.get_ancestor(Gtk.ScrolledWindow)
        position = scroller.get_vadjustment().get_value
        height = loop.call(scroller.get_allocated_height)
        self.assertEqual(loop.call(position), 0)
        bottom = self.place(scroller, dy=height - 15)
        screen.carry(self.place(self.tab(0, 1, self.right)), bottom)
        self.until(lambda: position() >= scroller.get_vadjustment().get_upper()
                   - scroller.get_vadjustment().get_page_size(), "it scrolls down", 10)
        screen.button(False)
        self.becomes(["x", "l2"], lambda: self.outline()[7][1])
        self.assertEqual(loop.call(lambda: self.window.drag_timer), 0)
        screen.carry(self.place(self.tab(0, 0, self.right)), self.place(scroller, dy=15))
        self.until(lambda: position() == 0, "it scrolls up", 10)
        screen.button(False)
        self.becomes(["x", "l1"], lambda: self.outline()[0][1])


class Saving(Dashboard):
    def test_save_what_runs(self):
        self.press("儲存現況")
        dialog = self.dialog(ui.SaveDialog)
        self.press("取代目前顯示的「手動存檔」", dialog)
        self.press("儲存", dialog)
        self.until(lambda: len(self.disk()) == 2, "it is written")
        self.assertEqual(self.outline(self.disk()), [("live", ["l1", "l2"]), ("one", [""])])

    def titles(self):
        return sorted(s["title"] for s in self.window.store.saves())

    def names(self):
        return [n for n, _ in self.outline()]

    def choose(self, title):
        """Pick a save from the list, by the keyboard as the list is a menu."""
        key = loop.call(lambda: self.window.store.find(title))
        self.until(self.window.saves.is_sensitive, "the list can be used")
        loop.call(lambda: self.window.saves.set_active_id(key))

    def test_save_under_a_name_and_go_back(self):
        self.press("儲存現況")
        dialog = self.dialog(ui.SaveDialog)
        self.until(lambda: dialog.get_focus() is dialog.entry, "the name can be typed")
        self.assertTrue(loop.call(dialog.title))  # a name is proposed
        screen.type("work")
        screen.key("Return")
        self.closed(dialog)
        self.becomes(["work", "手動存檔"], self.titles)
        self.becomes(["live", "one"], self.names)
        self.until(lambda: "work" in (self.window.saves.get_active_text() or ""), "the list shows it")
        self.assertEqual(len(self.disk()), 3)  # the first one is as it was
        self.choose("手動存檔")
        self.becomes(["one", "two", "three"], self.names)
        # The same name again is refused
        self.press("儲存現況")
        dialog = self.dialog(ui.SaveDialog)
        screen.type("work")
        self.becomes("已經有同名的存檔", dialog.error.get_text)
        self.assertFalse(loop.call(dialog.get_widget_for_response(Gtk.ResponseType.OK).get_sensitive))
        self.press("取消", dialog)
        self.closed(dialog)
        self.assertEqual(loop.call(self.titles), ["work", "手動存檔"])

    def test_edits_are_not_lost_by_choosing(self):
        loop.call(lambda: self.window.store.create(self.saved, "work"))
        loop.call(lambda: self.window.load(True))
        self.click(self.tip("從手動存檔刪除這個視窗（不會關閉執行中的視窗）", self.left.card(0)))
        self.becomes(["two", "three"], self.names)
        self.choose("手動存檔")
        question = self.dialog(Gtk.MessageDialog)
        self.press("取消", question)
        self.closed(question)
        self.until(lambda: "work" in self.window.saves.get_active_text(), "the list goes back")
        self.assertEqual(loop.call(self.names), ["two", "three"])
        self.choose("手動存檔")
        self.press("套用", self.dialog(Gtk.MessageDialog))
        self.becomes(["one", "two", "three"], self.names)
        self.choose("work")
        self.becomes(["two", "three"], self.names)

    def test_rename_and_delete_a_save(self):
        self.click(self.tip("修改這份手動存檔的名稱"))
        dialog = self.dialog(ui.SaveDialog)
        self.until(lambda: dialog.get_focus() is dialog.entry, "the name can be typed")
        screen.type("home")
        screen.key("Return")
        self.closed(dialog)
        self.becomes(["home"], self.titles)
        loop.call(lambda: self.window.store.create(self.saved, "work"))
        loop.call(lambda: self.window.load(True))
        self.click(self.tip("刪除這份手動存檔"))
        question = self.dialog(Gtk.MessageDialog)
        self.press("刪除", question)
        self.closed(question)
        self.becomes(["home"], self.titles)
        self.assertEqual(loop.call(lambda: self.window.store.snapshots()[0]["state"]["title"]), "work")

    def test_snapshot_as_another_save(self):
        self.click(self.tip("從手動存檔刪除這個視窗（不會關閉執行中的視窗）", self.left.card(0)))
        self.press("套用編輯")
        self.until(lambda: len(self.disk()) == 2, "it is written")
        self.press("快照管理")
        dialog = self.dialog(ui.SnapshotDialog)
        self.click(loop.call(lambda: dialog.list.get_row_at_index(0)))
        self.press("加為新的手動存檔", dialog)
        self.becomes(2, lambda: len(self.titles()))
        self.becomes(["one", "two", "three"], self.names)
        self.assertEqual(len(self.disk()), 2)

    def test_restore_only_what_is_chosen(self):
        with mock.patch.object(ui.restore, "launch") as launch:
            self.press("還原管理")
            dialog = self.dialog(ui.RestoreDialog)
            self.click(dialog.heads[0])  # counts although the next click follows at once
            self.press("開啟選取的視窗", dialog)
            self.closed(dialog)
            self.until(lambda: launch.called, "it is started")
        self.assertEqual([w["label"] for w in launch.call_args[0][0]], ["two", "three"])

    def test_restore_list_is_folded(self):
        self.press("還原管理")
        dialog = self.dialog(ui.RestoreDialog)
        opened = lambda: [d.get_mapped() for d in dialog.details]
        ok = lambda: dialog.get_widget_for_response(Gtk.ResponseType.OK).get_sensitive()
        self.becomes([False] * 3, opened)
        self.click(dialog.heads[1])
        chosen = lambda: {i for i, c in enumerate(dialog.checks) if c.get_active()}
        self.becomes({0, 2}, chosen)  # one click chooses
        self.assertEqual(self.stays(opened), [False] * 3)
        self.click(dialog.heads[1])
        self.becomes({0, 1, 2}, chosen)
        changes = []
        loop.call(lambda: dialog.checks[1].connect("toggled", lambda *_: changes.append(1)))
        self.click(dialog.heads[1], 2)
        self.becomes([False, True, False], opened)
        self.click(dialog.heads[1], 2)  # at once
        self.becomes([False] * 3, opened)
        time.sleep(0.5)
        self.assertEqual(changes, [])  # not even for a moment
        self.click(self.tip("展開或收合細目", dialog))
        self.becomes([True, False, False], opened)
        self.press("全消", dialog)
        self.becomes(set(), dialog.selected)
        self.becomes(False, ok)
        self.click(dialog.checks[2])
        self.becomes({2}, dialog.selected)
        self.becomes("已選 1 / 3 個視窗", dialog.count.get_text)
        self.press("全選", dialog)
        self.becomes({0, 1, 2}, dialog.selected)
        self.becomes(True, ok)
        self.assertEqual(loop.call(opened), [True, False, False])
        self.press("取消", dialog)
        self.closed(dialog)

    def test_go_back_to_a_snapshot(self):
        self.click(self.tip("從手動存檔刪除這個視窗（不會關閉執行中的視窗）", self.left.card(0)))
        self.press("套用編輯")
        self.until(lambda: len(self.disk()) == 2, "it is written")
        self.press("快照管理")
        dialog = self.dialog(ui.SnapshotDialog)
        self.click(loop.call(lambda: dialog.list.get_row_at_index(0)))
        self.press("取代目前的存檔", dialog)
        self.until(lambda: len(self.disk()) == 3, "it is back")


class OtherConversations(Dashboard):
    saved = state(window(split(term(), term(agy=claude())), name="one"))
    running = [window(term(agy=claude()), name="live"), window(term(codex=claude()), name="other")]

    def setUp(self):
        super().setUp()
        live = {"name": "Plan", "cwd": "/tmp", "pid": 2, "tty": None}
        self.ctx = Ctx(live=[dict(live, session_id=B, status="busy")],
                       agy=[dict(live, session_id=A, status="busy"),
                            dict(live, session_id=B, status="idle", name="Other")],
                       codex=[dict(live, session_id=A, status="idle", name="Fix")])

    def test_shown_like_claude(self):
        def stats():
            return {w.get_children()[1].get_text(): w.get_children()[0].get_text()
                    for w in self.window.stats.get_children()}
        self.becomes(("1", "2", "1", "2", "2"), lambda: tuple(stats().get(k) for k in ("Claude", "Agy", "Codex", "忙碌", "閒置")))
        for pane, kind, texts in ((self.right.panes[0], "agy", ("✦", "Plan", "忙碌")),
                                  (self.right.panes[1], "codex", ("◆", "Fix", "閒置"))):
            self.becomes(True, lambda: pane.get_style_context().has_class(kind))
            for text in texts:
                self.widget(pane, label=text)
        # The one that is in no save is pointed out
        self.becomes(True, lambda: "Agy: Other" in self.window.extra.get_text())
        self.assertNotIn("Agy: Plan", loop.call(self.window.extra.get_text))
        self.assertEqual(loop.call(lambda: self.left.tab_pane(0, 0)), 1)


class NothingSaved(Dashboard):
    saved = None

    def test_first_window_is_dragged(self):
        self.drag(self.right.panes[0], self.empty_place())
        self.becomes([("live", ["l1", "l2"])], lambda: self.outline() if self.window.state else None)
        self.press("套用編輯")
        self.until(lambda: os.path.exists(self.path), "it is written")


if __name__ == "__main__":
    unittest.main()
