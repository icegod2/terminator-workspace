"""On a Wayland desktop, run through XWayland: Wayland lets no program move the
windows of another one, which is what the work mode does."""
import os

# Tells the plugin to take GDK_BACKEND away again, so that it does not reach
# the programs started in the terminals
MARK = "TWS_X11"


def wayland():
    return bool(os.environ.get("WAYLAND_DISPLAY"))


def through_x11(env):
    """The environment in which a GTK program uses XWayland, if there is one.
    A backend the user has chosen stays."""
    if env.get("WAYLAND_DISPLAY") and env.get("DISPLAY") and not env.get("GDK_BACKEND"):
        return {**env, "GDK_BACKEND": "x11,wayland", MARK: "1"}
    return dict(env)
