import ast
import glob
import json
import os
import pty
import re
import select
import shlex
import shutil
import socket
import sqlite3
import string
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

from configobj import ConfigObj

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from tws import autosave, capture, i18n, procs, restore, session, settings, store as S, theme  # noqa: E402
from tws.english import ENGLISH  # noqa: E402
from tws.providers import BY_KEY, agy, codex  # noqa: E402

settings.DEFAULTS["language"] = settings.values["language"] = "zh"  # whatever the system uses

A = "b049e040-0983-4626-a34e-8a628aa136b8"
B = "c049e040-0983-4626-a34e-8a628aa136b8"
C = "d049e040-0983-4626-a34e-8a628aa136b8"


def term(cwd="/tmp", **programs):
    return {"type": "Terminal", "cwd": cwd, "programs": programs}


def claude(sid=A, cwd="/tmp"):
    return {"session_id": sid, "cwd": cwd}


def split(a, b, kind="HPaned", ratio=0.5):
    return {"type": kind, "ratio": ratio, "children": [a, b]}


def window(*layouts, name="", tabs=None):
    return {"name": name, "size": [800, 600], "tabs": [
        {"name": (tabs or [""] * len(layouts))[i], "layout": x} for i, x in enumerate(layouts)]}


def state(*windows):
    return {"version": 1, "saved_at": "", "windows": list(windows)}


class Ctx:
    def __init__(self, procs=None, sessions=(), live=(), transcripts=(A, B), errors=(), agy=(), codex=()):
        self.procs, self.errors = procs or {}, dict.fromkeys(errors, "x")
        self.data = {
            "tmux": {"sessions": {f"${i}": {"name": n, "panes": []} for i, n in enumerate(sessions)},
                     "clients": {}},
            "claude": {"live": list(live),
                       "transcripts": {t: {"session_id": t, "title": "", "cwd": "/tmp", "mtime": 0}
                                       for t in transcripts}},
            **{key: {"live": list(live),
                     "transcripts": {t: {"session_id": t, "title": "", "cwd": "/tmp", "mtime": 0}
                                     for t in transcripts}} for key, live in (("agy", agy), ("codex", codex))},
            "command": None}


def steps(st, ctx, selected=None):
    return [s for w in restore.plan(st, ctx, selected) for t in w["tabs"] for s in t["terminals"]]


class TempDirs(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        for name in ("state", "rt", "claude/sessions", "claude/projects/p", "agy/conversations", "agy/presence"):
            os.makedirs(os.path.join(self.dir, name))
        p = mock.patch.dict(os.environ, TWS_STATE_DIR=self.dir + "/state",
                            TWS_RUNTIME_DIR=self.dir + "/rt", TMUX_TMPDIR=self.dir,
                            CLAUDE_CONFIG_DIR=self.dir + "/claude",
                            CODEX_HOME=self.dir + "/codex")
        p.start()
        self.addCleanup(p.stop)
        p = mock.patch.object(agy, "data_dir", lambda: self.dir + "/agy")
        p.start()
        self.addCleanup(p.stop)


class Store(TempDirs):
    def setUp(self):
        super().setUp()
        self.store = S.Store()

    def test_write_snapshots_and_private_modes(self):
        one, two = state(window(term(), name="1")), state(window(term(), name="2"))
        digest = self.store.write(one, None, "a")
        self.store.write(two, digest, "b")
        self.assertEqual(self.store.load()[0], two)
        snaps = self.store.snapshots()
        self.assertEqual([s["state"] for s in snaps], [one])
        for path in (self.store.path, snaps[0]["path"]):
            self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(self.store.snapshot_dir).st_mode & 0o777, 0o700)

    def test_conflict_keeps_the_other_version(self):
        digest = self.store.write(state(window(term())), None, "a")
        other = state(window(term(), name="other"))
        self.store.write(other, digest, "b")
        with self.assertRaises(S.Conflict):
            self.store.write(state(window(term(), name="mine")), digest, "c")
        self.assertEqual(self.store.load()[0], other)

    def titles(self):
        return sorted(s["title"] for s in self.store.saves())

    def test_several_saves(self):
        one, two = state(window(term(), name="1")), state(window(term(), name="2"))
        self.store.write(one, None, "a")
        self.assertEqual(self.store.title(), "手動存檔")
        first = self.store.active
        self.store.create(two, "work")
        self.assertEqual(self.titles(), ["work", "手動存檔"])
        self.assertEqual(self.store.load()[0], dict(two, title="work"))
        self.assertEqual(self.store.load(key=first)[0], one)
        self.assertEqual(S.Store().active, self.store.active)  # remembered
        for title in ("work", "手動存檔"):
            with self.assertRaises(S.Invalid):
                self.store.create(one, title)
        self.assertEqual(self.store.unique("work"), "work (2)")
        # Replacing the contents keeps the name; the other save is left alone
        self.store.write(one, self.store.digest(), "b")
        self.assertEqual(self.store.title(), "work")
        self.store.switch(first)
        self.assertEqual(self.store.load()[0], one)
        self.store.rename("home")
        self.assertEqual(self.titles(), ["home", "work"])
        with self.assertRaises(S.Invalid):
            self.store.rename("work")
        self.assertEqual(os.stat(self.store.path).st_mode & 0o777, 0o600)

    def test_delete_a_save(self):
        self.store.write(state(window(term(), name="1")), None, "a")
        self.store.create(state(window(term(), name="2")), "work")
        self.store.delete()
        self.assertEqual(self.titles(), ["手動存檔"])
        self.assertEqual(self.store.snapshots()[0]["state"]["title"], "work")
        self.store.delete()
        self.assertEqual((self.store.saves(), self.store.load()), ([], (None, None)))
        self.store.create(state(window(term())), "again")
        self.assertEqual(S.Store().title(), "again")

    def test_damaged_saves(self):
        self.store.write(state(window(term())), None, "a")
        self.store.create(state(window(term())), "work")
        with open(self.store.path, "w") as f:
            f.write("{")
        self.assertEqual(self.titles(), ["手動存檔", "（已損壞）"])
        path = self.store.path
        self.store.delete()
        self.assertTrue(os.path.exists(path + ".damaged"))
        self.assertEqual(self.store.title(), "手動存檔")
        with open(os.path.join(self.store.folder, "active"), "w") as f:
            f.write("../../etc/x")
        self.assertEqual(S.Store().active, "current")

    def test_all_saves_can_be_restored(self):
        self.store.write(state(window(term())), None, "a")
        self.store.create(state(window(term()), window(term())), "work")
        found = autosave.sources(self.store)
        self.assertEqual([k for k, _, _ in found], ["manual", "save:current"])
        self.assertIn("「work」", found[0][1])
        self.assertEqual([len(s["windows"]) for _, _, s in found], [2, 1])

    def test_prune_spares_named(self):
        digest = self.store.write(state(window(term())), None, "a")
        self.store.snapshot("重要")
        with mock.patch.dict(S.KEEP, {"": 3}):
            for i in range(6):
                digest = self.store.write(state(window(term(), name=str(i))), digest, "x")
        self.assertEqual(len(self.store.snapshots()), 4)
        self.assertEqual(self.store.snapshots()[-1]["name"], "重要")

    def test_invalid_is_refused(self):
        for bad in (term(cwd="rel"), term(claude=claude(sid="x; rm -rf /")), term(command={"line": " "}),
                    term(command={"line": "a\nb"}), term(tmux={"session": "a:b"}),
                    term(tmux={"session": "-x"}), dict(split(term(), term()), children=[term()])):
            with self.assertRaises(S.Invalid, msg=bad):
                self.store.write(state(window(bad)), None, "x")
        self.assertIsNone(self.store.load()[0])

    def test_unknown_programs_survive(self):
        st = state(window(term(vim={"file": "x"})))
        self.store.write(st, None, "x")
        self.assertEqual(self.store.load()[0], st)


class CarryOver(unittest.TestCase):
    def test_by_claude_id_even_when_moved(self):
        old = state(window(term(claude=claude()), name="專案", tabs=["t"]))
        new = state(window(split(term(), term(cwd="/usr", claude=claude()))))
        self.assertEqual(S.carry_over(old, new), [])
        self.assertEqual((new["windows"][0]["name"], new["windows"][0]["tabs"][0]["name"]), ("專案", "t"))

    def test_command_by_place(self):
        old = state(window(split(term(), term(command={"line": "make"}))))
        new = state(window(split(term(), term())))
        self.assertEqual(S.carry_over(old, new), [])
        self.assertEqual(new["windows"][0]["tabs"][0]["layout"]["children"][1]["programs"],
                         {"command": {"line": "make"}})

    def test_command_that_changed_directory(self):
        cmd = {"line": "mkdir -p x && cd x; exec bash"}
        tmux = {"session": "s"}
        for old_name, new_name, sibling in (("t", "t", {}), ("", "", {"tmux": tmux})):
            old = state(window(split(term("/usr", **sibling), term("/tmp", command=cmd)), tabs=[old_name]))
            new = state(window(split(term("/var", **sibling), term("/tmp/x")), tabs=[new_name]))
            self.assertEqual(S.carry_over(old, new), [])
            pane = new["windows"][0]["tabs"][0]["layout"]["children"][1]
            self.assertEqual((pane["cwd"], pane["programs"]), ("/tmp", {"command": cmd}))
        # another tab altogether: reported, not guessed
        new = state(window(split(term("/var"), term("/tmp/x")), tabs=["other"]))
        self.assertTrue(S.carry_over(state(window(split(term("/usr"), term("/tmp", command=cmd)),
                                                  tabs=["t"])), new))

    def test_ambiguous_is_reported_not_guessed(self):
        old = state(window(term(command={"line": "make"}), term()))
        new = state(window(term(), term()))
        remarks = S.carry_over(old, new)
        self.assertTrue(any("make" in r for r in remarks))
        self.assertTrue(all(not t["programs"] for *_, t in S.all_terminals(new)))

    def test_running_conversation_wins_over_command(self):
        for key in ("claude", "agy", "codex"):
            old = state(window(term(command={"line": "make"})))
            new = state(window(term(**{key: claude()})))
            self.assertTrue(S.carry_over(old, new))
            self.assertNotIn("command", new["windows"][0]["tabs"][0]["layout"]["programs"])

    def test_agy_is_recognised_elsewhere(self):
        old = state(window(term("/a", agy=claude()), name="mine"))
        new = state(window(term("/b", agy=claude())))
        S.carry_over(old, new)
        self.assertEqual(new["windows"][0]["name"], "mine")
        self.assertEqual(S.counterpart(old, new["windows"][0]), 0)
        self.assertTrue(any(A in line for line in S.outline(old)))


class Plan(unittest.TestCase):
    def test_claude(self):
        (s,) = steps(state(window(term(claude=claude()))), Ctx())
        self.assertIn(f"claude --resume {A}", s["run"])

    def test_claude_never_opened_twice(self):
        live = [{"session_id": A, "name": "", "status": ""}]
        (s,) = steps(state(window(term(claude=claude()))), Ctx(live=live))
        self.assertIsNone(s["run"])
        a, b = steps(state(window(split(term(claude=claude()), term(claude=claude())))), Ctx())
        self.assertTrue(a["run"] and not b["run"] and b["notes"])

    def test_agy_and_codex(self):
        for key, command in (("agy", f"agy --conversation={A}"), ("codex", f"codex resume {A}")):
            with self.subTest(key):
                self.check(key, command)

    def check(self, key, command):
        def run(data, ctx=None):
            (s,) = steps(state(window(term(**{key: data}))), ctx or Ctx())
            return s["run"], s["notes"]
        self.assertIn(command, run(claude())[0])
        live = [{"session_id": A, "name": "", "status": ""}]
        for data, ctx, word in ((claude(), Ctx(**{key: live}), "別處"), (claude(C), None, "對話檔"),
                                (claude(cwd="/nowhere"), None, "目錄")):
            line, (note,) = run(data, ctx)
            self.assertIsNone(line)
            self.assertIn(BY_KEY[key].label, note)
            self.assertIn(word, note)
        a, b = steps(state(window(split(term(**{key: claude()}), term(**{key: claude()})))), Ctx())
        self.assertTrue(a["run"] and not b["run"] and b["notes"])
        # The same id of another program is something else
        a, b = steps(state(window(split(term(**{key: claude()}), term(claude=claude())))), Ctx())
        self.assertTrue(a["run"] and b["run"])

    def test_claude_without_transcript(self):
        (s,) = steps(state(window(term(claude=claude()))), Ctx(transcripts=()))
        self.assertTrue(s["run"] is None and s["notes"])

    def test_existing_tmux_is_only_attached(self):
        st = state(window(term(tmux={"session": "s"}, command={"line": "make"})))
        (s,) = steps(st, Ctx(sessions=["s"]))
        self.assertTrue(s["attach"] and s["run"] is None)
        (s,) = steps(st, Ctx())
        self.assertEqual((s["attach"], s["show"]), (False, "make"))

    def test_selection(self):
        self.assertEqual(len(steps(state(window(term()), window(term(), term())), Ctx(), {1})), 2)


class TmuxRebuild(unittest.TestCase):
    """Against a private tmux server."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = d.name
        env = {k: v for k, v in os.environ.items() if k not in ("TMUX", "TMUX_PANE")}
        self.env = dict(env, TMUX_TMPDIR=d.name)
        self.tmux("-f", "/dev/null", "new-session", "-d", "-s", "keep")
        self.addCleanup(self.tmux, "kill-server")

    def tmux(self, *args):
        return subprocess.run(["tmux", *args], env=self.env, capture_output=True, text=True).stdout

    def test_windows_panes_and_layout(self):
        marker = os.path.join(self.dir, "ran")
        pane = lambda cwd, active=False, **p: {"active": active, "cwd": cwd, "programs": p}
        layout = "b045,120x40,0,0{60x40,0,0,0,59x40,61,0[59x31,61,0,1,59x8,61,32,2]}"
        t = term("/usr", tmux={"session": "a b#1", "windows": [
            {"index": 2, "name": "", "active": False, "layout": layout,
             "panes": [pane("/etc"), pane("/var", True), pane("/tmp", command={"line": f"touch {marker}"})]},
            {"index": 5, "name": "my #win", "active": True, "layout": "ab00,120x40,0,0,3",
             "panes": [{"active": True, "shown": True}]}]})
        st = S.validate(state(window(t)))
        (s,) = steps(st, Ctx())
        for path, text in restore.build_session(s, self.dir + "/1").items():
            with open(path, "w") as f:
                f.write(text)
        for _ in range(2):  # the second run must find it and do nothing
            subprocess.run(["bash", self.dir + "/1-tmux.sh"], env=self.env, stdin=subprocess.DEVNULL)
        rows = self.tmux("list-panes", "-s", "-t", "=a b#1", "-F", "#{window_index} #{window_active}"
                         "#{pane_active} #{pane_current_path} #{window_name}").splitlines()
        self.assertEqual([r.split(" ")[:3] for r in rows],
                         [["2", "00", "/etc"], ["2", "01", "/var"], ["2", "00", "/tmp"], ["5", "11", "/usr"]])
        self.assertTrue(rows[-1].endswith(" my #win"))
        got = self.tmux("display", "-p", "-t", "=a b#1:2", "#{window_layout}")
        sizes = lambda text: re.findall(r"\d+x\d+,\d+,\d+", text)
        self.assertEqual(sizes(got), sizes(layout))
        for _ in range(50):
            if os.path.exists(marker):
                break
            time.sleep(0.1)
        self.assertTrue(os.path.exists(marker))

    def test_bad_structure_is_refused(self):
        good = {"index": 0, "name": "", "active": True, "layout": "b25d,80x24,0,0,0",
                "panes": [{"active": True, "shown": True}]}
        for bad in (dict(good, layout="x; rm"), dict(good, index="0; x"), dict(good, panes=[])):
            with self.assertRaises(S.Invalid):
                S.validate(state(window(term(tmux={"session": "s", "windows": [bad]}))))


class Config(unittest.TestCase):
    def build(self, st, user=""):
        with tempfile.NamedTemporaryFile("w", suffix=".conf", encoding="utf-8") as f:
            f.write(user)
            f.flush()
            config, files = restore.build_config(restore.plan(st, Ctx()), "/r", f.name)
        config.filename = None
        lines = [x.decode() if isinstance(x, bytes) else x for x in config.write()]
        return ConfigObj(lines), files  # interpolation on, as in Terminator

    def test_names_round_trip(self):
        names = ["a, b #1", "it's", 'say "hi"', "%(x)s"]
        config, _ = self.build(state(window(*[term()] * 4, name="專案, #1", tabs=names)))
        layout = config["layouts"][restore.LAYOUT]
        by_type = {v["type"]: v for v in layout.values()}
        self.assertEqual(by_type["Window"]["title"], "專案, #1")
        self.assertEqual(by_type["Notebook"]["labels"], names[:3] + ["% (x)s"])

    def test_single_tab_has_no_notebook(self):
        config, files = self.build(state(window(split(term(), term()), tabs=["test"])))
        kinds = [v["type"] for v in config["layouts"][restore.LAYOUT].values()]
        self.assertEqual(kinds, ["Window", "HPaned", "Terminal", "Terminal"])
        self.assertEqual(len(files), 2)

    def test_keeps_profile_and_enables_plugin(self):
        t = dict(term(), profile="mine")
        config, _ = self.build(state(window(t)), "[global_config]\n  enabled_plugins = X\n"
                               "[profiles]\n  [[mine]]\n    font = Mono 9\n")
        self.assertEqual(config["global_config"]["enabled_plugins"], ["X", restore.PLUGIN])
        prof = config["profiles"][next(p for p in config["profiles"] if p != "mine")]
        self.assertEqual((prof["font"], prof["use_custom_command"]), ("Mono 9", "True"))
        name = next(p for p in config["profiles"] if p != "mine")
        self.assertEqual(capture.original_profile(name), "mine")

    def test_scripts_are_valid_shell(self):
        line = """echo "it's $HOME" 'x' # 中文"""
        for programs in ({}, {"command": {"line": line}}, {"claude": claude(cwd="/tmp")},
                         {"agy": claude(cwd="/tmp")}, {"codex": claude(cwd="/tmp")},
                         {"tmux": {"session": "a b#'"}, "command": {"line": line}}):
            _, files = self.build(state(window(term("/tmp/a'b c", **programs))))
            for text in files.values():
                self.assertEqual(subprocess.run(["bash", "-n"], input=text, text=True).returncode, 0)


class Desktop(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # GDK connects when it is imported, and test_ui needs it on another screen
        with mock.patch.dict(os.environ, DISPLAY="", WAYLAND_DISPLAY="", GDK_BACKEND="x11"):
            from tws import desktop  # noqa: F401

    def test_areas(self):
        from tws import desktop
        self.assertEqual(desktop.halves((1920, 27, 1920, 1053)),
                         ((1920, 27, 420, 1053), (2340, 27, 1500, 1053)))
        self.assertEqual(desktop.halves((0, 0, 600, 400))[0], (0, 0, 300, 400))
        area = (360, 27, 1560, 1053)
        self.assertTrue(desktop.near((360, 27, 1551, 1040), area))
        self.assertFalse(desktop.near((400, 27, 1560, 1053), area))
        self.assertFalse(desktop.near((360, 27, 800, 600), area))

    def test_which_window(self):
        from tws.desktop import choose
        a, b = (1, 50, (0, 0, 500, 337), (500, 300)), (2, 50, (9, 9, 500, 337), (500, 300))
        other = (3, 60, (0, 0, 500, 337), (500, 300))
        place = {"terminator": 50, "xid": None, "position": [9, 9], "size": [500, 300]}
        self.assertEqual(choose(place, [a, b, other]), 2)
        self.assertEqual(choose(place, [a, other]), 1)  # the only one it has
        self.assertIsNone(choose(place, [a, a]))
        self.assertIsNone(choose(place, [b, b]))
        self.assertEqual(choose(dict(place, xid=1), [a, b]), 1)
        self.assertIsNone(choose(dict(place, xid=3), [a, b, other]))


class Texts(unittest.TestCase):
    HAN = re.compile(r"[\u3001-\u9fff\uff00-\uffef]")

    def setUp(self):
        self.addCleanup(i18n.set_language, "zh")

    def test_everything_is_translated(self):
        """Every Chinese text goes through tr() or noop() and is in english.py."""
        used = set()
        for path in glob.glob(ROOT + "/tws/**/*.py", recursive=True) + [ROOT + "/tws.py"]:
            if path.endswith(("english.py", "i18n.py")):
                continue
            with open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read())
            fine = set()
            for n in ast.walk(tree):
                if isinstance(n, ast.Call) and getattr(n.func, "id", "") in ("tr", "noop") \
                        and isinstance(n.args[0], ast.Constant):
                    fine.add(id(n.args[0]))
                    if n.func.id == "tr" or self.HAN.search(n.args[0].value):
                        used.add(n.args[0].value)
            for n in ast.walk(tree):
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and self.HAN.search(n.value) \
                        and id(n) not in fine:
                    # A reason of a snapshot and a default are translated when shown
                    self.assertIn(n.value, ("前", "快照", "修改"), f"{path}:{n.lineno}")
        self.assertEqual(used - set(ENGLISH), set())

    def test_translations_take_the_same_values(self):
        fields = lambda text: sorted(f or str(i) for i, f in enumerate(
            x[1] for x in string.Formatter().parse(text) if x[1] is not None))
        for chinese, english in ENGLISH.items():
            for text in english if isinstance(english, tuple) else (english,):
                self.assertEqual(fields(text), fields(chinese), chinese)
                self.assertIsNone(self.HAN.search(text.replace("＋", "")), text)

    def test_one_and_several(self):
        self.assertEqual(i18n.tr("{} 個指令", 1), "1 個指令")
        i18n.set_language("en")
        self.assertEqual([i18n.tr("{} 個指令", n) for n in (1, 2)], ["1 command", "2 commands"])
        self.assertEqual(i18n.tr("not known {}", 3), "not known 3")

    def test_remote_message_survives_the_quotes(self):
        from tws.providers.command import remote_shell
        for language in i18n.LANGUAGES:
            i18n.set_language(language)
            # A computer without bash, as far as the script can tell
            line = "PATH=/nonexistent SHELL=/bin/true /bin/" + remote_shell(["x"])
            out = subprocess.run(["sh", "-c", line], capture_output=True, text=True).stdout
            self.assertEqual(out.strip(), i18n.tr("tws: 遠端沒有 bash 或 base64，指令沒有執行"))


class Settings(TempDirs):
    def setUp(self):
        super().setUp()
        self.addCleanup(settings._use)
        self.addCleanup(settings.values.update, settings.DEFAULTS)

    def test_kept_and_checked(self):
        settings.load()
        self.assertEqual((i18n.current, theme.current), ("zh", "nord"))
        settings.change("language", "en")
        settings.change("theme", "gruvbox")
        settings.change("tray", False)
        settings.values.update(settings.DEFAULTS)
        settings.load()
        self.assertEqual((i18n.current, theme.current, settings.values["tray"]), ("en", "gruvbox", False))
        for text in ("{", "[]", '{"language": ["en"], "theme": "green", "tray": 0}'):
            with open(self.dir + "/state/settings.json", "w") as f:
                f.write(text)
            settings.load()
            self.assertEqual(settings.values, settings.DEFAULTS)

    def test_first_language_is_that_of_the_system(self):
        for env, want in (({"LANG": "zh_TW.UTF-8"}, "zh"), ({"LANG": "de_DE.UTF-8"}, "en"), ({}, "en"),
                          ({"LANG": "zh_TW.UTF-8", "LC_ALL": "C"}, "en")):
            with mock.patch.dict(os.environ, env, clear=True):
                self.assertEqual(settings.system_language(), want)

    def test_colors_can_be_read(self):
        def light(color):
            parts = [int(color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
            parts = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
            return sum(a * b for a, b in zip(parts, (0.2126, 0.7152, 0.0722)))
        for name, (_, colors) in theme.THEMES.items():
            for key in ("text", "main", "dim", "accent", "info", "red"):
                contrast = (light(colors[key]) + 0.05) / (light(colors["raised"]) + 0.05)
                self.assertGreater(contrast, 4.5, f"{name} {key}")
            for key in ("saved", "text", "main", "dim", "accent", "info", "red"):
                contrast = (light(colors[key]) + 0.05) / (light(colors["saved_bg"]) + 0.05)
                self.assertGreater(contrast, 4.5, f"{name} {key} on the side of the save")


class Session(TempDirs):
    def test_without_a_desktop(self):
        env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
        # GDK finds the real desktop by this folder as well
        env.update(XDG_RUNTIME_DIR=self.dir, DBUS_SESSION_BUS_ADDRESS="unix:path=/nonexistent")
        res = subprocess.run([sys.executable, ROOT + "/tws.py"], env=env, text=True, capture_output=True,
                             stdin=subprocess.DEVNULL, timeout=20)
        self.assertEqual(res.returncode, 1)
        self.assertIn("tws", res.stderr)
        self.assertNotIn("Traceback", res.stderr)

    def test_background(self):
        self.assertEqual(session.detach([sys.executable, "-c", "print('why'); raise SystemExit(3)"], 10), (3, "why\n"))
        self.assertEqual(session.detach([sys.executable, "-c", "print('again')"], 10), (0, "again\n"))
        told = self.dir + "/told"
        text = "import os, time; open(%r, 'w').write(f'{os.getpid()} {os.getsid(0)}'); time.sleep(30)" % told
        self.assertIsNone(session.detach([sys.executable, "-c", text]))
        with open(told) as f:
            pid, sid = map(int, f.read().split())
        self.addCleanup(os.waitpid, pid, 0)
        self.addCleanup(os.kill, pid, 9)
        self.assertEqual(pid, sid)  # closing the terminal does not end it

    def test_xwayland(self):
        both = {"WAYLAND_DISPLAY": "wayland-0", "DISPLAY": ":0"}
        self.assertEqual(session.through_x11(both), {**both, "GDK_BACKEND": "x11,wayland", "TWS_X11": "1"})
        for env in ({"DISPLAY": ":0"}, {"WAYLAND_DISPLAY": "wayland-0"}, {**both, "GDK_BACKEND": "wayland"}):
            self.assertEqual(session.through_x11(env), env)


class Install(unittest.TestCase):
    """install.sh in a home of its own; systemctl, gsettings and Terminator are fakes."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.home = d.name + "/a home"
        self.bin = d.name + "/bin"
        self.config = self.home + "/.config/terminator/config"
        os.makedirs(self.bin)
        os.makedirs(os.path.dirname(self.config))
        for name in ("terminator", "systemctl"):
            self.program(name, f'echo "$@" >> "{d.name}/{name}.log"')
        self.calls = d.name + "/systemctl.log"
        # Must be a fake: the real one would change the desktop of whoever runs the tests
        self.shortcut = d.name + "/shortcut"
        os.symlink("terminator", self.bin + "/x-terminal-emulator")
        self.program("gsettings", f"""case $1 in
            get) echo "'$(cat "{self.shortcut}")'" ;;
            set) printf %s "$4" > "{self.shortcut}" ;;
            reset) printf x-terminal-emulator > "{self.shortcut}" ;;
        esac""")
        self.terminal("x-terminal-emulator")
        data = d.name + "/share"
        os.makedirs(data + "/applications")
        with open(data + "/applications/terminator.desktop", "w") as f:
            f.write("[Desktop Entry]\nName=Terminator\nTryExec=terminator\nExec=terminator\n"
                    "[Other]\nExec=terminator --new-tab\n")
        # No bus: the Terminator of whoever runs the tests must not notice
        self.env = {"HOME": self.home, "PATH": self.bin + ":/usr/bin:/bin", "LANG": "C.UTF-8",
                    "DBUS_SESSION_BUS_ADDRESS": "unix:path=/nonexistent", "PYTHONDONTWRITEBYTECODE": "1",
                    "XDG_DATA_DIRS": data}
        with open(self.config, "w") as f:
            f.write("[global_config]\n  enabled_plugins = Mine, Other\n[profiles]\n  [[default]]\n    font = x\n")

    def terminal(self, name=None):
        """What Ctrl+Alt+T opens; set if a name is given."""
        if name:
            with open(self.shortcut, "w") as f:
                f.write(name)
        with open(self.shortcut) as f:
            return f.read()

    def program(self, name, text):
        with open(f"{self.bin}/{name}", "w") as f:
            f.write("#!/bin/sh\n" + text + "\n")
        os.chmod(f"{self.bin}/{name}", 0o755)

    def run_it(self, *args, code=0, **env):
        res = subprocess.run([ROOT + "/install.sh", *args], env={**self.env, **env}, text=True,
                             capture_output=True, stdin=subprocess.DEVNULL, timeout=30)
        self.assertEqual(res.returncode, code, res.stdout + res.stderr)
        return res.stdout + res.stderr

    def files(self):
        """Path and content; a link counts as where it leads to."""
        found = {}
        for folder, _, names in os.walk(self.home):
            for name in names:
                path = os.path.join(folder, name)
                with open(path) as f:
                    found[os.path.relpath(path, self.home)] = os.readlink(path) if os.path.islink(path) else f.read()
        return found

    def plugins(self):
        return ConfigObj(self.config)["global_config"]["enabled_plugins"]

    def test_install_twice_then_remove(self):
        before = set(self.files())
        self.run_it("--autostart")
        self.assertEqual(self.plugins(), ["Mine", "Other", "TerminatorWorkspace"])
        once = self.files()
        new = {p for p in set(once) - before if ".bak." not in p}
        self.assertEqual(new, {
            ".local/bin/tws", ".local/bin/tws-terminator", ".local/share/applications/terminator.desktop",
            ".local/share/applications/io.github.icegod2.TerminatorWorkspace.desktop",
            ".config/autostart/io.github.icegod2.TerminatorWorkspace.desktop",
            ".config/terminator/plugins/terminator_workspace.py",
            ".config/systemd/user/tws-autosave.service", ".config/systemd/user/tws-autosave.timer"})
        login = ".config/autostart/io.github.icegod2.TerminatorWorkspace.desktop"
        self.assertIn(f'Exec=python3 "{ROOT}/tws.py" gui --hidden\n', once[login])
        with open(f"{self.home}/{login}", "w") as f:
            f.write(once[".local/share/applications/io.github.icegod2.TerminatorWorkspace.desktop"])  # as 1.1 did
        self.run_it()
        self.assertEqual(self.files(), once)
        saves = self.home + "/.local/state/terminator-workspace"
        os.makedirs(saves)
        with open(saves + "/current.json", "w") as f:
            f.write("{}")
        self.assertIn(saves, self.run_it("--uninstall"))
        left = self.files()
        self.assertEqual({p for p in left if ".bak." not in p},
                         before | {".local/state/terminator-workspace/current.json"})
        self.assertEqual(self.plugins(), ["Mine", "Other"])
        self.assertEqual(ConfigObj(self.config)["profiles"]["default"]["font"], "x")
        with open(self.calls) as f:
            self.assertIn("--user disable --now tws-autosave.timer", f.read())
        self.run_it("--uninstall")  # nothing left to do
        self.assertEqual(self.files(), left)

    def test_xwayland(self):
        wrapper = self.home + "/.local/bin/tws-terminator"
        entry = ".local/share/applications/terminator.desktop"
        self.run_it()
        once = self.files()
        self.assertEqual(self.terminal(), wrapper)
        self.assertEqual(once[entry], "[Desktop Entry]\nX-TerminatorWorkspace=true\nName=Terminator\n"
                         f'TryExec=terminator\nExec="{wrapper}"\n[Other]\nExec="{wrapper}" --new-tab\n')
        self.run_it()
        self.assertEqual((self.files(), self.terminal()), (once, wrapper))

        self.program("terminator", 'echo "$GDK_BACKEND/$TWS_X11/$*"')
        for env, want in (({"WAYLAND_DISPLAY": "w", "DISPLAY": ":0"}, "x11,wayland/1/-x a b\n"),
                          ({"DISPLAY": ":0"}, "//-x a b\n")):
            out = subprocess.run([wrapper, "-x", "a b"], env={**self.env, **env}, text=True, capture_output=True)
            self.assertEqual(out.stdout, want)

        self.run_it("--uninstall")
        self.assertEqual(self.terminal(), "x-terminal-emulator")
        self.assertFalse({entry, ".local/bin/tws-terminator"} & set(self.files()))

    def test_xwayland_keeps_what_the_user_chose(self):
        self.program("other", "")
        self.terminal("other")
        entry = self.home + "/.local/share/applications/terminator.desktop"
        os.makedirs(os.path.dirname(entry))
        with open(entry, "w") as f:
            f.write("mine")
        self.assertIn("it is your own", self.run_it())
        self.assertEqual(self.terminal(), "other")
        self.run_it("--uninstall")
        self.assertEqual(self.terminal(), "other")
        with open(entry) as f:
            self.assertEqual(f.read(), "mine")

    def test_nothing_is_changed_if_something_is_missing(self):
        before = self.files()
        lib = os.path.dirname(self.bin) + "/lib"
        os.makedirs(lib)
        with open(lib + "/configobj.py", "w") as f:
            f.write("raise ImportError")
        os.remove(self.bin + "/terminator")
        # Nor may the one of this computer be found
        for name in ("bash", "sh", "python3", "dirname", "readlink", "env", "cat"):
            os.symlink(f"/usr/bin/{name}", f"{self.bin}/{name}")
        out = self.run_it(code=1, PYTHONPATH=lib, PATH=self.bin)
        self.assertIn("sudo apt install python3-configobj terminator\n", out)
        self.assertEqual(self.files(), before)

    def test_command_of_another_folder_is_kept(self):
        os.makedirs(self.home + "/.local/bin")
        os.symlink("/usr/bin/true", self.home + "/.local/bin/tws")
        self.run_it("--uninstall")
        self.assertEqual(os.readlink(self.home + "/.local/bin/tws"), "/usr/bin/true")

    def test_without_user_services(self):
        self.program("systemctl", "exit 1")
        self.assertIn("no systemd user services", self.run_it())
        self.assertFalse(os.path.exists(self.home + "/.config/systemd"))
        self.assertTrue(os.path.islink(self.home + "/.local/bin/tws"))
        self.run_it("--uninstall")

    def test_always_in_english(self):
        os.makedirs(self.home + "/.local/state/terminator-workspace")
        with open(self.home + "/.local/state/terminator-workspace/settings.json", "w") as f:
            f.write('{"language": "zh"}')
        for args in (["--help"], ["--autostart"], [], ["--no-autostart"], ["--uninstall"]):
            self.assertTrue(self.run_it(*args, LANG="zh_TW.UTF-8").isascii(), args)


class Splits(unittest.TestCase):
    def test_split_and_remove(self):
        a, b = dict(term("/a", command={"line": "x"}), profile="p"), term("/b")
        st = state(window(split(a, b)))
        layout = st["windows"][0]["tabs"][0]["layout"]
        new = S.split(layout["children"][0], "VPaned")
        S.validate(st)
        self.assertEqual(new, dict(term("/a"), profile="p"))
        self.assertEqual(layout, split(split(dict(term("/a", command={"line": "x"}), profile="p"), new, "VPaned"), b))
        old = layout["children"][0]["children"][0]
        self.assertTrue(S.remove(layout, old))
        self.assertEqual(layout, split(new, b))
        self.assertTrue(S.remove(layout, layout["children"][1]))
        self.assertEqual(layout, new)
        self.assertFalse(S.remove(layout, layout))


class Counterpart(unittest.TestCase):
    def test_found_by_session_then_by_name(self):
        st = state(window(term(), name="x"), window(term(tmux={"session": "s"}), name="y"),
                   window(term(claude=claude()), term(tmux={"session": "t"}), name="z"))
        find = lambda *t, name="": S.counterpart(st, window(*t, name=name))
        self.assertEqual(find(term(tmux={"session": "s"}), name="x"), 1)
        self.assertEqual(find(term(claude=claude()), term(tmux={"session": "s"}), term(tmux={"session": "t"})), 2)
        self.assertEqual(find(term(), name="x"), 0)
        self.assertIsNone(find(term()))
        self.assertIsNone(find(term(tmux={"session": "new"}), name="new"))


    def test_tab(self):
        st = state(window(term(), term(tmux={"session": "s"}), tabs=["a", "b"]),
                   window(term(), term(tmux={"session": "s"}), term(claude=claude()), tabs=["a", "x", "c"]))
        find = lambda t, n=None, name="": S.tab_counterpart(st, {"name": name, "layout": t}, n)
        self.assertEqual(find(term(claude=claude()), 0, "a"), (1, 2))
        self.assertEqual([find(term(tmux={"session": "s"}), n) for n in (0, 1, None)], [(0, 1), (1, 1), (0, 1)])
        self.assertEqual(find(term(), 1, "a"), (1, 0))
        self.assertIsNone(find(term(), None, "a"))
        self.assertIsNone(find(term(), 0, "c"))
        self.assertIsNone(S.tab_counterpart(state(), {"name": "", "layout": term()}))


class Commands(TempDirs):
    """Runs the generated scripts on a terminal of their own."""
    command = BY_KEY["command"]

    def play(self, data, typed="exit\n", ssh=None, program="command", fake=None):
        home = os.path.join(self.dir, "home")
        os.makedirs(home + "/bin", exist_ok=True)
        with open(home + "/.bashrc", "w") as f:
            f.write("PS1='READY> '\nalias hi='echo aliased'\n")
        if ssh:
            with open(home + "/bin/ssh", "w") as f:
                f.write(ssh)
            os.chmod(home + "/bin/ssh", 0o755)
        if fake:
            with open(f"{home}/bin/{program}", "w") as f:
                f.write(fake)
            os.chmod(f"{home}/bin/{program}", 0o755)
        (s,) = steps(S.validate(state(window(term(self.dir, **{program: data})))), Ctx())
        script = os.path.join(self.dir, "1.sh")
        with open(script, "w") as f:
            f.write(restore.scripts(s, script)[script])
        pid, fd = pty.fork()
        if not pid:
            env = dict(os.environ, HOME=home, PATH=home + "/bin:" + os.environ["PATH"], SHELL="/bin/bash",
                       TERM="dumb")
            os.execvpe("bash", ["bash", script], env)
        out, end = b"", time.time() + 10
        typed = [typed] if isinstance(typed, str) else list(typed)
        while time.time() < end:
            if select.select([fd], [], [], 0.1)[0]:
                try:
                    part = os.read(fd, 65536)
                except OSError:
                    break
                out += part
            wait = typed and (typed[0] if isinstance(typed[0], tuple) else ("READY> ", typed[0]))
            if wait and wait[0].encode() in out:
                out = out.replace(wait[0].encode(), b"<seen>")
                time.sleep(0.2)
                os.write(fd, wait[1].encode())
                typed.pop(0)
        else:
            os.kill(pid, 9)
            self.fail("did not end: " + out.decode())
        os.waitpid(pid, 0)
        os.close(fd)
        self.assertFalse(typed)
        return out.decode()

    def test_lines_share_one_shell(self):
        out = self.play({"lines": ["mkdir 'a b'; cd 'a b'", " ", "export X='it'\\''s 中文'", "hi",
                                   'echo "[$X] ${PWD##*/}"']}, ["echo now $X ${PWD##*/}\n", "exit\n"])
        self.assertIn("\naliased", out)
        self.assertIn("[it's 中文] a b", out)
        self.assertIn("\nnow it's 中文 a b", out)

    def test_failure_stops(self):
        for bad in ("cd /nowhere", "if then"):
            out = self.play({"lines": ["echo one", bad, "touch never"]})
            self.assertIn("第 2 個指令失敗", out)
            self.assertFalse(os.path.exists(self.dir + "/never"))

    def test_interrupt_leads_to_the_prompt(self):
        self.play({"lines": ["echo STARTED; sleep 60", "touch never"]}, [("\nSTARTED", "\3"), "exit\n"])
        self.assertFalse(os.path.exists(self.dir + "/never"))

    def test_prompt_works_after_leaving_a_conversation(self):
        fake = ("#!/usr/bin/python3\nimport os, sys, termios, tty\n"
                "old = termios.tcgetattr(0)\ntty.setraw(0)\nprint('RUNNING', *sys.argv[1:], end='\\r\\n', flush=True)\n"
                "while os.read(0, 1) != b'\\3': pass\n"
                "termios.tcsetattr(0, termios.TCSADRAIN, old)\n")
        for program, option in (("claude", f"--resume {A}"), ("agy", f"--conversation={A}"),
                                ("codex", f"resume {A}")):
            out = self.play(claude(cwd=self.dir), [("RUNNING", "\3"), "hi; echo in $PWD; exit\n"],
                            program=program, fake=fake)
            self.assertIn(option, out)
            self.assertIn(f"\naliased\r\nin {self.dir}\r\n", out)
            self.assertNotIn("job control", out)

    def test_ssh(self):
        # Like sshd: hands the command to the login shell, as one string
        for shell in ("bash", "dash"):
            fake = ('#!/bin/bash\nprintf "%s\\n" "$1" "$2" "$3" "$#" > ~/args\n'
                    f"FAR=1 {shell} -c \"${{@: -1}}\"\n")
            os.makedirs(self.dir + "/home", exist_ok=True)
            with open(self.dir + "/home/.profile", "w") as f:
                f.write(". ~/.bashrc; PS1='THERE> '\n")
            out = self.play({"host": "me@far", "lines": ["cd /usr", """echo "it's 中文 $FAR $PWD" # x"""]},
                            [("THERE> ", "pwd; exit\n"), "echo back $FAR.; exit\n"], ssh=fake)
            self.assertIn("it's 中文 1 /usr", out)
            self.assertIn("\nback .", out)
            with open(self.dir + "/home/args") as f:
                self.assertEqual(f.read().split("\n")[:4], ["-t", "--", "me@far", "4"])
        self.play({"host": "far"}, ssh='#!/bin/bash\necho "$@" > ~/args\nexit 255\n')
        with open(self.dir + "/home/args") as f:
            self.assertEqual(f.read(), "-- far\n")

    def test_validate(self):
        ok = lambda **d: self.assertIsNone(self.command.validate(d), d)
        bad = lambda **d: self.assertTrue(self.command.validate(d), d)
        for host in ("far", "me@far.example.com", "ssh://me@far:2222", "10.0.0.1", "fe80::1", "ssh://[::1]:22"):
            ok(host=host)
        for host in ("-oProxyCommand=x", "a b", "me@-far", "far;x", "$(x)", "far:22", "far\n", "ssh://-x", "@far"):
            bad(host=host, lines=["ls"])
        ok(line="make")
        ok(lines=["", "make"])
        for data in ({}, {"lines": [" "]}, {"lines": "ls"}, {"lines": [1]}, {"lines": ["a\nb"]}, {"host": 1}):
            bad(**data)

    def test_running_ssh_is_recognised(self):
        for argv, want in (("ssh far", "far"), ("/usr/bin/ssh -p 22 -l me far", "ssh://me@far:22"),
                           ("ssh -p22 me@far", "ssh://me@far:22")):
            self.assertEqual(self.command.from_argv(argv.split()), {"host": want, "lines": []})
        for argv in ("ssh far ls", "ssh -L 1:b:2 far", "ssh", "ssh -p", "vim far", "ssh -l me you@far"):
            self.assertEqual(self.command.from_argv(argv.split()), {"lines": [argv]})

    def test_shown_in_full(self):
        a, b = ({"host": "far", "lines": ["one", x]} for x in ("two", "three"))
        self.assertTrue(S.diff(state(window(term(command=a))), state(window(term(command=b)))))
        (s,) = steps(state(window(term(command=a))), Ctx())
        self.assertEqual(restore.action(s), "執行 ssh far，在遠端依序執行\n  1. one\n  2. two")

    def test_several_are_carried_over(self):
        data = {"host": "far", "lines": ["one", "two"]}
        new = state(window(term()))
        self.assertEqual(S.carry_over(state(window(term(command=data))), new), [])
        self.assertEqual(new["windows"][0]["tabs"][0]["layout"]["programs"], {"command": data})


class AgyFiles(TempDirs):
    """Real open files of this very process, in a data directory of their own."""

    def setUp(self):
        super().setUp()
        self.procs = {os.getpid(): {"pid": os.getpid(), "comm": "agy", "tty": "/dev/pts/1"}}

    def talk(self, sid, kind=".db"):
        open(f"{self.dir}/agy/conversations/{sid}{kind}", "w").close()

    def lock(self, sid):
        f = open(f"{self.dir}/agy/presence/{sid}.lock", "w")
        self.addCleanup(f.close)
        return f

    def database(self, *rows):
        db = sqlite3.connect(self.dir + "/agy/conversation_summaries.db")
        db.execute("CREATE TABLE conversation_summaries "
                   "(conversation_id, title, preview, workspace_uris, status)")
        db.executemany("INSERT INTO conversation_summaries VALUES (?, ?, ?, ?, ?)", rows)
        db.commit()
        db.close()

    def look(self):
        ctx = capture.Context(self.procs)
        self.assertEqual(ctx.errors, {})
        term = {"tty": "/dev/pts/1", "warnings": [], "programs": {}}
        return ctx, BY_KEY["agy"].detect(term, ctx), term["warnings"]

    def test_only_an_open_lock_counts(self):
        self.lock(A).close()  # left behind
        self.assertEqual(self.look()[1:], (None, []))
        one = self.lock(B)
        self.assertEqual(self.look()[1:], (claude(B, os.getcwd()), []))
        self.lock(C)
        _, found, warnings = self.look()
        self.assertTrue(found is None and len(warnings) == 1)
        one.close()
        self.assertEqual(self.look()[1]["session_id"], C)
        self.procs[os.getpid()]["comm"] = "python3"
        self.assertIsNone(self.look()[1])

    def test_a_server_is_no_terminal(self):
        self.procs[os.getpid()]["tty"] = None
        self.assertEqual(self.look()[0].data["agy"]["live"], [])
        self.lock(A)  # open all the same: must not be opened twice
        self.talk(A)
        ctx, found, _ = self.look()
        self.assertIsNone(found)
        self.assertIsNone(BY_KEY["agy"].launch(claude(A), ctx)[0])

    def test_titles_places_and_status(self):
        self.database((A, "", "two\nlines", '["file:///a%20b"]', "CASCADE_RUN_STATUS_IDLE"),
                      (B, "title", "preview", "", "CASCADE_RUN_STATUS_RUNNING"),
                      (C, "", "", "broken", "CASCADE_RUN_STATUS_NEW"))
        self.talk(A, ".pb")
        self.talk(B)
        self.talk("no-id")
        self.lock(B)
        ctx, _, _ = self.look()
        known, provider = ctx.data["agy"]["transcripts"], BY_KEY["agy"]
        self.assertEqual({k: (v["title"], v["cwd"]) for k, v in known.items()},
                         {A: ("two lines", "/a b"), B: ("title", "")})
        self.assertEqual([c[0] for c in provider.fields[0].choices(ctx)], [claude(A, "/a b")])
        self.assertEqual([provider.status(claude(x), ctx).level for x in (A, B, C)], ["off", "busy", "bad"])
        self.lock(C)
        self.assertEqual(provider.status(claude(C), self.look()[0]).text, "執行中")

    def test_works_without_the_database(self):
        self.talk(A)
        self.lock(B)
        for text in (None, "this is no database"):
            if text:
                with open(self.dir + "/agy/conversation_summaries.db", "w") as f:
                    f.write(text)
            ctx, found, _ = self.look()
            self.assertEqual(found["session_id"], B)
            self.assertEqual(BY_KEY["agy"].launch(claude(A), ctx), (f"agy --conversation={A}", None))
        shutil.rmtree(self.dir + "/agy")
        self.assertEqual(self.look()[0].data["agy"]["transcripts"], {})


class CodexFiles(TempDirs):
    """Made-up processes and what they have open; the files are real."""
    OLD, NEW, NEXT = ("01a2d62c-%04x-7000-8000-000000000000" % n for n in (1, 2, 3))

    def setUp(self):
        super().setUp()
        self.procs, self.open, self.cwd, self.args = {}, {}, {}, {}
        # Started right before NEW was made
        self.now = codex.created(self.NEW)
        for patch in (mock.patch.object(codex, "open_files", lambda pid: self.open[pid]),
                      mock.patch.object(codex, "started", lambda p: p["start"]),
                      mock.patch.object(procs, "cwd", lambda pid: self.cwd[pid]),
                      mock.patch.object(procs, "cmdline", lambda pid: self.args[pid])):
            patch.start()
            self.addCleanup(patch.stop)

    def run_codex(self, pid, *sids, cwd="/w", tty=True, args=()):
        self.procs[pid] = {"pid": pid, "comm": "codex", "start": self.now,
                           "tty": f"/dev/pts/{pid}" if tty else None}
        self.open[pid] = [f"{self.dir}/codex/thread-writer-locks/{x}.lock" for x in sids]
        self.cwd[pid], self.args[pid] = cwd, ["codex", *args]

    def serve(self, *sids):
        self.run_codex(1, *sids, cwd="/", tty=False, args=("app-server", "--listen", "unix://"))

    def talk(self, *sids):
        folder = self.dir + "/codex/sessions/2027/01/02"
        os.makedirs(folder, exist_ok=True)
        for sid in sids:
            open(f"{folder}/rollout-2027-01-02T19-09-48-{sid}.jsonl", "w").close()

    def database(self, threads, turns=(), number=5):
        os.makedirs(self.dir + "/codex", exist_ok=True)
        for name, table, rows in (
                (f"state_{number}", "threads (id, title, name, cwd, source)", threads),
                ("thread_history_1", "thread_turns (thread_id, status, started_at, rollout_ordinal)", turns)):
            db = sqlite3.connect(f"{self.dir}/codex/{name}.sqlite")
            db.execute(f"CREATE TABLE IF NOT EXISTS {table}")
            for row in rows:
                db.execute(f"INSERT INTO {table} VALUES ({', '.join('?' * len(row))})", row)
            db.commit()
            db.close()

    def look(self, pid):
        """(session id or None, number of warnings) for the terminal of a process"""
        ctx = capture.Context(self.procs)
        self.assertEqual(ctx.errors, {})
        term = {"tty": f"/dev/pts/{pid}", "warnings": [], "programs": {}}
        found = BY_KEY["codex"].detect(term, ctx)
        self.ctx = ctx
        return found and found["session_id"], len(term["warnings"])

    def test_on_its_own(self):
        self.talk(self.OLD, self.NEW, C)
        self.database([(self.OLD, "x", None, "/w", "cli"), (self.NEW, "x", None, "/w", "cli"),
                       (C, "x", None, "/w", '{"subagent":{}}')])
        self.run_codex(2, self.OLD, C)  # with a helper of its own
        self.run_codex(3, self.NEW)     # in the same directory
        self.run_codex(4, self.NEXT)    # nothing said
        self.assertEqual([self.look(n) for n in (2, 3, 4)], [(self.OLD, 0), (self.NEW, 0), (None, 0)])
        self.assertNotIn(C, self.ctx.data["codex"]["transcripts"])
        self.assertIsNone(BY_KEY["codex"].launch(claude(self.OLD), self.ctx)[0])

    def test_behind_a_server(self):
        self.talk(self.OLD, self.NEW)
        self.database([(self.OLD, "x", None, "/w", "cli"), (self.NEW, "x", None, "/v", "cli")])
        self.serve(self.OLD, self.NEW)
        self.run_codex(2)
        self.run_codex(3, cwd="/v")
        self.assertEqual([self.look(n) for n in (2, 3)], [(self.OLD, 0), (self.NEW, 0)])
        self.run_codex(4, cwd="/elsewhere")
        self.assertEqual(self.look(4), (None, 0))
        self.run_codex(5)  # a second one in the same directory
        self.assertEqual([self.look(n) for n in (2, 5)], [(None, 1), (None, 1)])

    def test_server_keeps_those_of_closed_terminals(self):
        self.talk(self.OLD, self.NEW)
        self.database([(self.OLD, "x", None, "/w", "cli"), (self.NEW, "x", None, "/w", "cli")])
        self.serve(self.OLD)
        self.look(1)  # only the server holds it: can be opened again
        self.assertEqual(BY_KEY["codex"].launch(claude(self.OLD), self.ctx), (f"codex resume {self.OLD}", None))
        self.run_codex(2)
        self.serve(self.OLD, self.NEW)
        self.assertEqual(self.look(2), (None, 1))
        self.serve(self.OLD, self.NEXT)  # may show the one in which nothing was said
        self.assertEqual(self.look(2), (None, 1))
        self.now += 60  # but not if that is older than the terminal
        self.run_codex(2)
        self.assertEqual(self.look(2), (self.OLD, 0))

    def test_titles_and_status(self):
        at = int(self.now)
        self.talk(self.OLD, self.NEW, self.NEXT)
        self.database([(self.OLD, "old", None, "/w", "cli")], number=4)  # an earlier version's
        self.database([(self.OLD, "first\nmessage " + "x" * 90, None, "/w", "cli"),
                       (self.NEW, "first message", "name", "/w", "cli"), (self.NEXT, "", "", "/w", "cli")],
                      [(self.OLD, "completed", at, 1), (self.OLD, "inProgress", at + 5, 2),
                       (self.NEW, "inProgress", at - 500, 1)], number=10)
        for pid, sid in ((2, self.OLD), (3, self.NEW), (4, self.NEXT)):
            self.run_codex(pid, sid)
        self.look(2)
        provider = BY_KEY["codex"]
        title = lambda sid: provider.title(claude(sid), self.ctx)
        self.assertTrue(title(self.OLD).startswith("first message xxx") and len(title(self.OLD)) == 80)
        self.assertEqual(title(self.NEW), "name")
        # The second was cut off before this process started
        self.assertEqual([provider.status(claude(x), self.ctx).text for x in (self.OLD, self.NEW, self.NEXT)],
                         ["忙碌", "閒置", "執行中"])

    def test_works_without_databases(self):
        self.talk(self.OLD)
        self.run_codex(2, self.OLD)
        self.assertEqual(self.look(2), (self.OLD, 0))
        for name in ("state_5", "thread_history_1"):
            with open(f"{self.dir}/codex/{name}.sqlite", "w") as f:
                f.write("this is no database")
        self.assertEqual(self.look(2), (self.OLD, 0))
        shutil.rmtree(self.dir + "/codex")
        self.assertEqual(self.look(2), (None, 0))


class Capture(TempDirs):
    """A fake plugin and fake processes; no Terminator involved."""

    def setUp(self):
        super().setUp()
        self.pid = os.getpid()
        def p(pid, ppid, comm, tty, pgrp=None, tpgid=None):
            return {"pid": pid, "ppid": ppid, "comm": comm, "tty": tty, "pgrp": pgrp or pid,
                    "tpgid": tpgid or pid, "start": str(pid)}
        self.procs = {x["pid"]: x for x in (
            p(self.pid, 1, "terminator", None),
            p(10, self.pid, "bash", "/dev/pts/1", tpgid=11), p(11, 10, "claude", "/dev/pts/1", tpgid=11),
            p(20, self.pid, "bash", "/dev/pts/2", tpgid=21), p(21, 20, "tmux: client", "/dev/pts/2", tpgid=21),
            p(30, 1, "bash", "/dev/pts/3", tpgid=31), p(31, 30, "claude", "/dev/pts/3", tpgid=31),
            p(40, 1, "bash", "/dev/pts/4", tpgid=41), p(41, 40, "claude", "/dev/pts/4", tpgid=41))}
        for pid, sid in ((11, A), (31, B), (41, C)):
            with open(f"{self.dir}/claude/sessions/{pid}.json", "w") as f:
                json.dump({"pid": pid, "sessionId": sid, "cwd": "/c", "procStart": str(pid)}, f)
        rows = {"list-sessions": ["$1 my s"], "list-panes": [
                    "$1 @1 0 1 1 30 /dev/pts/3 1 b25d,80x24,0,0,0 bash",
                    "$1 @2 4 0 1 40 /dev/pts/4 0 b25d,80x24,0,0,1 my win"],
                "list-clients": ["/dev/pts/2 $1"]}
        self.rows = rows
        for patch in (mock.patch.object(procs, "read_all", lambda: self.procs),
                      mock.patch.object(procs, "terminators", lambda _p: [self.pid]),
                      mock.patch.object(procs, "cwd", lambda pid: f"/cwd{pid}"),
                      mock.patch.object(procs, "cmdline", lambda pid: [self.procs[pid]["comm"]]),
                      mock.patch("tws.providers.tmux.run", lambda cmd, *a: rows[cmd])):
            patch.start()
            self.addCleanup(patch.stop)

    def serve(self, answer):
        sock = socket.socket(socket.AF_UNIX)
        sock.bind(f"{self.dir}/rt/{self.pid}.sock")
        sock.listen()
        self.addCleanup(sock.close)

        def loop():
            while True:
                try:
                    c, _ = sock.accept()
                except OSError:
                    return
                c.sendall(json.dumps(answer).encode())
                c.close()
        threading.Thread(target=loop, daemon=True).start()

    def test_asks_again_if_the_plugin_is_reloaded(self):
        path = f"{self.dir}/rt/{self.pid}.sock"

        def cut_off(times):
            """Like the plugin: closes while somebody is waiting to be let in."""
            with socket.socket(socket.AF_UNIX) as sock:
                sock.bind(path)
                sock.listen()
                select.select([sock], [], [], 5)
            os.unlink(path)
            if times > 1:
                cut_off(times - 1)
            else:
                self.serve({"protocol": 1, "pid": self.pid, "windows": []})
        reloads = threading.Thread(target=cut_off, args=(2,))
        reloads.start()
        self.addCleanup(reloads.join)
        while not os.path.exists(path):
            time.sleep(0.01)
        time.sleep(0.05)
        self.assertEqual(capture.ask(path)["windows"], [])

    def answer(self, **extra):
        def t(pid):
            return {"type": "Terminal", "pid": pid, "cwd": "/", "profile": "default", "title": ""}
        w = dict(window(split(t(10), t(20)), name="w"), auto_name="", zoomed=False, **extra)
        return {"protocol": 1, "pid": self.pid, "windows": [w]}

    def test_places_are_told_but_not_saved(self):
        self.serve(self.answer(xid=77, position=[1, 2], size=[3, 4]))
        found = capture.capture()
        self.assertEqual(found["places"], [{"terminator": self.pid, "xid": 77, "position": [1, 2],
                                            "size": [3, 4], "shells": [10, 20]}])
        self.assertEqual(capture.unattached(found["ctx"]), [])
        store = S.Store()
        capture.save(store)
        with open(store.path) as f:
            text = f.read()
        self.assertNotIn("xid", text)
        self.assertNotIn("shells", text)

    def test_sessions_shown_nowhere(self):
        self.rows["list-clients"] = []
        ctx = capture.Context(self.procs)
        found, = capture.unattached(ctx)
        self.assertEqual((found["cwd"], found["programs"]["tmux"]["session"],
                          found["programs"]["claude"]["session_id"]), ("/cwd31", "my s", B))

    def test_show_asks_the_plugin(self):
        self.assertIsNone(capture.show(self.pid, 10))  # an older plugin
        sock = socket.socket(socket.AF_UNIX)
        sock.bind(f"{self.dir}/rt/{self.pid}.show")
        sock.listen()
        self.addCleanup(sock.close)
        got = []

        def answer():
            for text in (b"ok", b"no"):
                c, _ = sock.accept()
                got.append(c.recv(32))
                c.sendall(text)
                c.close()
        threading.Thread(target=answer, daemon=True).start()
        self.assertEqual([capture.show(self.pid, n) for n in (10, 99)], [True, False])
        self.assertEqual(got, [b"10", b"99"])

    def test_links_by_pid(self):
        self.serve(self.answer())
        store = S.Store()
        self.assertEqual(capture.save(store), (True, [], []))
        one, two = [t for *_, t in S.all_terminals(store.load()[0])]
        self.assertEqual(one["programs"], {"claude": claude(A, "/c")})
        tmux = two["programs"].pop("tmux")
        self.assertEqual(two["programs"], {"claude": claude(B, "/c")})
        self.assertEqual([(w["index"], w["name"]) for w in tmux["windows"]], [(0, ""), (4, "my win")])
        self.assertEqual(tmux["windows"][0]["panes"], [{"active": True, "shown": True}])
        self.assertEqual(tmux["windows"][1]["panes"],
                         [{"active": True, "cwd": "/cwd41", "programs": {"claude": claude(C, "/c")}}])
        self.assertEqual((one["cwd"], two["cwd"]), ("/cwd11", "/cwd31"))

    def test_agy_in_a_terminal_and_in_tmux(self):
        for pid in (11, 41):
            self.procs[pid]["comm"] = "agy"
            os.unlink(f"{self.dir}/claude/sessions/{pid}.json")
        self.serve(self.answer())
        with mock.patch.object(agy, "opened", lambda pid: {11: [A], 41: [C]}[pid]):
            found = capture.capture()
        self.assertEqual((found["problems"], found["warnings"]), ([], []))
        one, two = [t for *_, t in S.all_terminals(found)]
        self.assertEqual(one["programs"], {"agy": claude(A, "/cwd11")})
        self.assertEqual(two["programs"]["claude"], claude(B, "/c"))
        self.assertEqual(two["programs"]["tmux"]["windows"][1]["panes"][0]["programs"],
                         {"agy": claude(C, "/cwd41")})
        S.validate(capture.new_state(found["windows"]))

    def test_reused_pid_is_not_claude(self):
        self.procs[11]["start"] = "999"
        self.serve(self.answer())
        one = [t for *_, t in S.all_terminals(capture.capture())][0]
        self.assertNotIn("claude", one["programs"])

    def test_missing_plugin_keeps_old_save(self):
        store = S.Store()
        old = state(window(term()))
        store.write(old, None, "x")
        for partial in (False, True):
            ok, problems, _ = capture.save(store, partial)
            self.assertTrue(not ok and problems)
        self.assertEqual(store.load()[0], old)

    def run_auto(self, store):
        return autosave.run(store)

    def test_autosave_writes_only_changes(self):
        self.serve(self.answer())
        store = S.Store()
        self.assertTrue(self.run_auto(store)[0])
        self.assertEqual(self.run_auto(store), (False, "沒有變動"))
        # another tmux pane is shown, sizes differ: still the same workspace
        self.rows["list-panes"] = ["$1 @1 0 0 1 30 /dev/pts/3 1 aaaa,90x30,0,0,0 bash",
                                   "$1 @2 4 1 1 40 /dev/pts/4 0 bbbb,90x30,0,0,1 my win"]
        self.assertEqual(self.run_auto(store), (False, "沒有變動"))
        self.rows["list-panes"].pop(0)
        self.assertTrue(self.run_auto(store)[0])

    def test_autosave_never_touches_the_manual_save(self):
        self.serve(self.answer())
        store = S.Store()
        manual = state(window(term("/usr"), name="mine"))
        store.write(manual, None, "x")
        with mock.patch.dict(S.KEEP, {"": 2, "auto": 1}):
            for i in range(4):
                self.procs[11]["comm"] = f"c{i}"
                with mock.patch.object(procs, "cwd", lambda pid: f"/cwd{i}"):
                    self.assertTrue(self.run_auto(store)[0])
        self.assertEqual(store.load()[0], manual)
        self.assertEqual([s["kind"] for s in store.snapshots()], ["auto"])

    def test_autosave_keeps_command_from_manual_save(self):
        self.serve(self.answer())
        store = S.Store()
        t = term(tmux={"session": "my s"}, command={"line": "make"})
        store.write(state(window(t)), None, "x")
        self.rows["list-panes"] = ["$1 @1 0 1 1 10 /dev/pts/9 1 aaaa,90x30,0,0,0 bash"]
        self.run_auto(store)
        two = [x for *_, x in S.all_terminals(store.load(auto=True)[0])][1]
        self.assertEqual(two["programs"]["command"], {"line": "make"})

    def test_reboot_sets_last_autosave_aside(self):
        self.serve(self.answer())
        store = S.Store()
        old = dict(state(window(term(), name="old")), boot_id="earlier", saved_at="2026-01-01T00:00:00")
        store.write_auto(old, None, "auto", "x")
        self.assertEqual(autosave.offer(store), old)  # before the first autosave
        for _ in range(3):
            self.run_auto(store)
        self.assertEqual(autosave.offer(store), old)  # and after it
        self.assertEqual([(s["kind"], s["state"]) for s in store.snapshots()], [("reboot", old)])
        self.assertEqual([k for k, _, _ in autosave.sources(store)], ["reboot", "auto"])
        autosave.restored(store)
        self.assertIsNone(autosave.offer(store))
        self.assertEqual(autosave.before_reboot(store), old)
        self.assertEqual(self.run_auto(store)[1], "剛還原，稍後再存")

    def test_damaged_autosave_is_replaced(self):
        self.serve(self.answer())
        store = S.Store()
        with open(store.auto_path, "w") as f:
            f.write("{")
        self.assertTrue(self.run_auto(store)[0])
        self.assertTrue(store.load(auto=True)[0])

    def test_zoomed_window_needs_consent(self):
        answer = self.answer()
        answer["windows"][0]["zoomed"] = True
        self.serve(answer)
        store = S.Store()
        self.assertFalse(capture.save(store)[0])
        self.assertTrue(capture.save(store, partial=True)[0])


if __name__ == "__main__":
    unittest.main()
