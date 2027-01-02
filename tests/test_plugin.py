"""Loads the plugin into the installed Terminator, on a screen of its own.

The other tests make up the plugin's answers, so only this one notices when
the plugin uses something that this version of Terminator does not have.
Settings, home and sockets are temporary; running windows are not touched.
"""
import glob
import os
import shutil
import signal
import site
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, HERE]
from screen import Screen  # noqa: E402
from tws import capture  # noqa: E402

CONFIG = """[global_config]
  enabled_plugins = TerminatorWorkspace, Zoom
[profiles]
  [[default]]
    use_custom_command = True
    custom_command = sleep 300
[layouts]
  [[default]]
    [[[window0]]]
      type = Window
      parent = ""
    [[[pane]]]
      type = HPaned
      parent = window0
    [[[left]]]
      type = Terminal
      parent = pane
    [[[right]]]
      type = Terminal
      parent = pane
"""

# Zooms the first terminal, or restores it, when the test sends a signal
ZOOM = """import signal
from gi.repository import GLib
from terminatorlib import plugin
from terminatorlib.terminator import Terminator
AVAILABLE = ["Zoom"]

def toggle():
    terminal = Terminator().terminals[0]
    terminal.unzoom() if terminal.is_zoomed() else terminal.maximise()
    return True

# As after a click on the label of a tab: no terminal has the keyboard
def lose():
    Terminator().windows[0].set_focus(None)
    return True

def tell():
    terminal = Terminator().windows and Terminator().windows[0].get_focussed_terminal()
    with open("focus", "w") as f:
        f.write(str(terminal.pid if terminal else ""))
    return True

class Zoom(plugin.Plugin):
    capabilities = ["session"]
    watch = GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, toggle)
    lose = GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR2, lose)
    tell = GLib.timeout_add(50, tell)
"""


class RealTerminator(unittest.TestCase):
    def setUp(self):
        if not shutil.which("terminator"):
            self.skipTest("需要 terminator")
        screen = Screen.open()
        if not screen:
            self.skipTest("需要 xvfb 與 libxtst6（sudo apt install xvfb）")
        self.addCleanup(screen.close)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        plugins = os.path.join(folder.name, "config", "terminator", "plugins")
        os.makedirs(plugins)
        shutil.copy(os.path.join(ROOT, "plugin", "terminator_workspace.py"), plugins)
        for path, text in ((os.path.join(plugins, "zoom.py"), ZOOM),
                           (os.path.join(os.path.dirname(plugins), "config"), CONFIG)):
            with open(path, "w") as f:
                f.write(text)
        self.sockets = os.path.join(folder.name, "sockets")
        env = dict(os.environ, DISPLAY=screen.name, GDK_BACKEND="x11", TWS_X11="1", NO_AT_BRIDGE="1",
                   HOME=folder.name, XDG_CONFIG_HOME=os.path.join(folder.name, "config"),
                   TWS_RUNTIME_DIR=self.sockets,
                   # A Terminator installed below the real home is still to be found
                   PYTHONUSERBASE=site.getuserbase())
        self.log = open(os.path.join(folder.name, "log"), "w+")
        self.addCleanup(self.log.close)
        # Without D-Bus, or a running Terminator would open the window instead
        self.terminator = subprocess.Popen(["terminator", "--no-dbus"], env=env, cwd=folder.name,
                                           stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log)
        self.addCleanup(self.terminator.wait)
        self.addCleanup(self.terminator.terminate)

    def until(self, test, what):
        end = time.monotonic() + 15
        while time.monotonic() < end and self.terminator.poll() is None:
            result = test()
            if result:
                return result
            time.sleep(0.05)
        self.log.seek(0)
        self.fail(f"{what}\n{self.log.read()}")

    def windows(self):
        """What the plugin tells; an error in the plugin fails the test."""
        return [w for path in glob.glob(os.path.join(self.sockets, "*.sock"))
                for w in capture.ask(path)["windows"]]

    def focus(self):
        with open(os.path.join(os.path.dirname(self.sockets), "focus")) as f:
            return f.read()

    def shells(self):
        pids = [t["pid"] for t in self.windows()[0]["tabs"][0]["layout"]["children"]]
        return pids if all(pids) else None

    def test_layout_and_zoom(self):
        self.until(lambda: [w["tabs"][0]["layout"]["type"] for w in self.windows()] == ["HPaned"],
                   "the split window is described")
        found, = self.windows()
        self.assertFalse(found["zoomed"])
        self.assertTrue(found["xid"])
        # The window is there a moment before its shells
        shells = self.until(self.shells, "both shells have started")
        self.assertEqual(len(set(shells)), 2)

        for shell in shells:  # XWayland is for Terminator, not for what runs in it
            with open(f"/proc/{shell}/environ") as f:
                names = {x.split("=")[0] for x in f.read().split("\0")}
            self.assertIn("DISPLAY", names)
            self.assertFalse(names & {"GDK_BACKEND", "TWS_X11"})

        self.terminator.send_signal(signal.SIGUSR1)
        self.until(lambda: self.windows()[0]["zoomed"], "the zoomed terminal is noticed")
        self.assertEqual(self.windows()[0]["tabs"][0]["layout"]["type"], "Terminal")
        self.terminator.send_signal(signal.SIGUSR1)
        self.until(lambda: not self.windows()[0]["zoomed"], "it is noticed that it was restored")

        with mock.patch.dict(os.environ, TWS_RUNTIME_DIR=self.sockets):
            self.assertTrue(capture.show(self.terminator.pid, shells[1]))
            self.assertFalse(capture.show(self.terminator.pid, 1))

            self.until(lambda: self.focus() == str(shells[1]), "the terminal has the keyboard")
            self.terminator.send_signal(signal.SIGUSR2)
            self.until(lambda: self.focus() == "", "no terminal has it")
            self.assertTrue(capture.focus(self.terminator.pid, found["xid"]))
            self.until(lambda: self.focus() == str(shells[1]), "the one used last has it again")
            self.assertFalse(capture.focus(self.terminator.pid, 1))


if __name__ == "__main__":
    unittest.main()
