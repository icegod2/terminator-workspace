"""A screen of its own with a mouse and a keyboard, for testing the dashboard.

The X server is Xvfb, which cannot be seen, or with WSDASH_TEST_VISIBLE=1 Xephyr,
a window on the desktop in which the tests can be watched. Input is
sent through the XTest extension, which programs cannot tell from real input.
The desktop's own mouse and keyboard are never touched.
"""
import ctypes
import os
import shutil
import subprocess
import threading
import time

SIZE = 1300, 900


class Screen:
    """Start with Screen.open(); None if this computer cannot do it."""

    def __init__(self, server, name):
        self.server, self.name = server, name
        self.x = ctypes.CDLL("libX11.so.6")
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.x.XStringToKeysym.restype = ctypes.c_ulong
        self.test = ctypes.CDLL("libXtst.so.6")
        self.display = ctypes.c_void_p(self.x.XOpenDisplay(name.encode()))

    @classmethod
    def open(cls):
        if os.environ.get("WSDASH_TEST_VISIBLE"):
            command = ["Xephyr", "-screen", "%dx%d" % SIZE, "-title", "wsdash 介面測試"]
        else:
            command = ["Xvfb", "-screen", "0", "%dx%dx24" % SIZE]
        if not shutil.which(command[0]):
            return None
        try:
            ctypes.CDLL("libXtst.so.6")
        except OSError:
            return None
        # The server picks a free number and tells it once it is ready
        get, put = os.pipe()
        server = subprocess.Popen(command + ["-displayfd", str(put), "-nolisten", "tcp"], pass_fds=[put],
                                  stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                  stderr=subprocess.DEVNULL)
        os.close(put)
        with os.fdopen(get) as f:
            number = f.readline().strip()
        if not number:
            server.wait()
            return None
        return cls(server, f":{number}")

    def close(self):
        self.server.terminate()
        self.server.wait()

    def _send(self, name, *args):
        getattr(self.test, name)(self.display, *args, 0)
        self.x.XSync(self.display, 0)
        time.sleep(0.015)

    def move(self, place):
        self._send("XTestFakeMotionEvent", -1, int(place[0]), int(place[1]))

    def button(self, down, number=1):
        self._send("XTestFakeButtonEvent", number, int(down))

    def click(self, place, times=1, number=1):
        self.move(place)
        for _ in range(times):
            self.button(True, number)
            self.button(False, number)

    def carry(self, start, end):
        """Press at one place and move to another, without letting go."""
        self.move(start)
        self.button(True)
        for i in range(1, 11):
            self.move([a + (b - a) * i / 10 for a, b in zip(start, end)])

    def key(self, name):
        code = self.x.XKeysymToKeycode(self.display, ctypes.c_ulong(self.x.XStringToKeysym(name.encode())))
        self._send("XTestFakeKeyEvent", code, 1)
        self._send("XTestFakeKeyEvent", code, 0)

    def type(self, text):
        """Lower case letters, digits and spaces."""
        for c in text:
            self.key("space" if c == " " else c)


class Loop:
    """Runs GTK in a thread, so that tests can be written from top to bottom
    although dialogs wait for an answer in a loop of their own."""

    def __init__(self):
        from gi.repository import GLib, Gtk
        self.glib, self.gtk = GLib, Gtk
        self.thread = threading.Thread(target=Gtk.main, daemon=True)
        self.thread.start()

    def call(self, work):
        """Result of work(), done by the GTK thread."""
        done, result = threading.Event(), {}

        def run():
            try:
                result["value"] = work()
            except BaseException as e:
                result["error"] = e
            done.set()
            return False
        self.glib.idle_add(run, priority=self.glib.PRIORITY_DEFAULT)
        if not done.wait(10):
            raise TimeoutError("the interface does not answer")
        if "error" in result:
            raise result["error"]
        return result["value"]

    def post(self, work):
        """Start work() that may open a dialog, so do not wait for its end."""
        self.glib.idle_add(lambda: work() and False)

    def stop(self):
        self.call(self.gtk.main_quit)
        self.thread.join(5)
