"""On a Wayland desktop, run through XWayland: Wayland lets no program move the
windows of another one, which is what the work mode does.

Started in a terminal, it goes on in the background."""
import os
import subprocess

from .store import private_dir, state_dir

# Tells the plugin to take GDK_BACKEND away again, so that it does not reach
# the programs started in the terminals
MARK = "TWS_X11"


IN_BACKGROUND = "TWS_BACKGROUND"


def wayland():
    return bool(os.environ.get("WAYLAND_DISPLAY"))


def through_x11(env):
    """The environment in which a GTK program uses XWayland, if there is one.
    A backend the user has chosen stays."""
    if env.get("WAYLAND_DISPLAY") and env.get("DISPLAY") and not env.get("GDK_BACKEND"):
        return {**env, "GDK_BACKEND": "x11,wayland", MARK: "1"}
    return dict(env)


def detach(command, wait=1.0):
    """Run a command that outlasts this terminal. Returns None if it goes on
    running, or else its exit code and what it wrote."""
    path = os.path.join(private_dir(state_dir()), "tws.log")
    # Another one may be running and writing to the same file
    mode = "ab" if os.path.exists(path) and os.path.getsize(path) < 100_000 else "wb"
    with open(path, mode) as log:
        start = log.seek(0, os.SEEK_END)
        process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                   env={**os.environ, IN_BACKGROUND: "1"}, cwd=os.path.expanduser("~"),
                                   start_new_session=True)
    try:
        code = process.wait(timeout=wait)
    except subprocess.TimeoutExpired:
        return None
    with open(path, errors="replace") as log:
        log.seek(start)
        return code, log.read()
