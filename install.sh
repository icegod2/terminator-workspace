#!/bin/bash
# Install the Terminator plugin, the tws command and a desktop entry.
# Everything goes into the user's home; run it again after an update.
set -e

here=$(dirname "$(readlink -f "$0")")
config_home="${XDG_CONFIG_HOME:-$HOME/.config}"

usage() {
    echo "Usage: ./install.sh [option]

  --autostart      start at login with only the icon in the top bar, without asking
  --no-autostart   do not open it at login, without asking
  --plugin-only    install only the Terminator plugin
  --uninstall      remove everything that was installed, but keep the saves
  -h, --help       show this help

Without an option it asks; where it cannot ask, as in a script, it keeps
what is set now."
}

autostart=ask plugin_only= uninstall=
for arg in "$@"; do
    case "$arg" in
        --autostart) autostart=yes ;;
        --no-autostart) autostart=no ;;
        --plugin-only) plugin_only=1 ;;
        --uninstall) uninstall=1 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "Error: unknown option $arg" >&2; usage >&2; exit 2 ;;
    esac
done

plugin="$config_home/terminator/plugins/terminator_workspace.py"
command="$HOME/.local/bin/tws"
entry="$HOME/.local/share/applications/io.github.icegod2.TerminatorWorkspace.desktop"
login="$config_home/autostart/io.github.icegod2.TerminatorWorkspace.desktop"
units="$config_home/systemd/user"
wrapper="$HOME/.local/bin/tws-terminator"
terminator_entry="$HOME/.local/share/applications/terminator.desktop"
mark="X-TerminatorWorkspace=true"
shortcut="org.gnome.desktop.default-applications.terminal"

check() {  # before anything is changed
    local missing="" packages="" line
    if ! command -v python3 >/dev/null; then
        echo "Error: python3 was not found" >&2
        exit 1
    fi
    while read -r line; do
        missing+="  - ${line#* }"$'\n'
        [ "${line%% *}" = - ] || packages+=" ${line%% *}"
    done < <(python3 - <<'PY'
import importlib
import sys
if sys.version_info < (3, 10):
    print("-", "Python 3.10 (%d.%d: %s)" % (*sys.version_info[:2], sys.executable))

def gtk():
    import gi
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")

for package, name, test in (
        ("python3-gi", "PyGObject", lambda: importlib.import_module("gi")),
        ("gir1.2-gtk-3.0", "GTK 3", gtk),
        ("python3-gi-cairo", "pycairo", lambda: importlib.import_module("cairo")),
        ("python3-configobj", "configobj", lambda: importlib.import_module("configobj")),
        ("python3-dbus", "dbus-python", lambda: importlib.import_module("dbus"))):
    try:
        test()
    except (ImportError, ValueError):
        print(package, name)
PY
    )
    if ! command -v terminator >/dev/null; then
        missing+="  - Terminator"$'\n' packages+=" terminator"
    fi
    if [ -n "$missing" ]; then
        echo "Error: these are missing; nothing was installed:" >&2
        printf %s "$missing" >&2
        if [ -n "$packages" ]; then
            echo "On Ubuntu or Debian, run:" >&2
            echo "  sudo apt install$packages" >&2
        fi
        echo "Checked with $(command -v python3)" >&2
        exit 1
    fi
}

plugin_setting() {  # add or remove
    python3 - "$config_home/terminator/config" "$1" <<'PY'
import os, shutil, sys, time
from configobj import ConfigObj
path, action, name = sys.argv[1], sys.argv[2], "TerminatorWorkspace"
exists = os.path.exists(path)
if action == "remove" and not exists:
    sys.exit()
config = ConfigObj(path if exists else None, encoding="utf-8", interpolation=False)
section = config.setdefault("global_config", {})
enabled = section.get("enabled_plugins",
                      ["LaunchpadBugURLHandler", "LaunchpadCodeURLHandler", "APTURLHandler"])
enabled = [enabled] if isinstance(enabled, str) else list(enabled)
if (name in enabled) == (action == "add"):
    if action == "add":
        print("The plugin is enabled already")
    sys.exit()
if exists:
    backup = f"{path}.bak.{time.strftime('%Y%m%d-%H%M%S')}"
    shutil.copy2(path, backup)
    print(f"Your settings were copied to {backup}")
section["enabled_plugins"] = [e for e in enabled if e and e != name] + [name] * (action == "add")
config.filename, config.indent_type = path, "  "
config.write()
if action == "add":
    print("The plugin is enabled in Terminator's settings")
else:
    print("The plugin is disabled in Terminator's settings")
PY
}

reload_terminator() {
    # Running instances must learn about it, or they write their old settings back
    python3 - <<'PY' 2>/dev/null || true
import dbus
bus = dbus.SessionBus()
for name in map(str, bus.list_names()):
    if name.startswith("net.tenshu.Terminator2"):
        bus.get_object(name, "/net/tenshu/Terminator2").reload_configuration(dbus_interface=name)
        print(name)
PY
}

xwayland_on() {
    local source="" folder now before=""
    now=$(gsettings get "$shortcut" exec 2>/dev/null | tr -d "'") || now=
    if [ -e "$wrapper" ]; then  # installed before
        before=$(sed -n 's/^# before: //p' "$wrapper")
    fi
    if [ "$now" != "$wrapper" ]; then
        before=
        # Only if Ctrl+Alt+T opens Terminator anyway
        if [ -n "$now" ] && [ "$(readlink -f "$(command -v "$now")")" = "$(readlink -f "$(command -v terminator)")" ]; then
            before=$now
        fi
    fi
    mkdir -p "$(dirname "$wrapper")" "$(dirname "$terminator_entry")"
    cat > "$wrapper" <<WRAPPER
#!/bin/sh
# Made by install.sh of Terminator Workspace: runs Terminator through XWayland
# before: $before
if [ -n "\$WAYLAND_DISPLAY" ] && [ -n "\$DISPLAY" ] && [ -z "\$GDK_BACKEND" ]; then
    export GDK_BACKEND=x11,wayland TWS_X11=1  # the plugin removes both again
fi
exec terminator "\$@"
WRAPPER
    chmod +x "$wrapper"
    if [ -n "$before" ] && [ "$now" != "$wrapper" ]; then
        gsettings set "$shortcut" exec "$wrapper" 2>/dev/null || true
    fi
    if [ -e "$terminator_entry" ] && ! grep -qx "$mark" "$terminator_entry"; then
        echo "Left $terminator_entry alone: it is your own; set its Exec to $wrapper yourself"
    else
        local IFS=:
        for folder in ${XDG_DATA_DIRS:-/usr/local/share:/usr/share}; do
            [ -z "$source" ] && [ -e "$folder/applications/terminator.desktop" ] &&
                source="$folder/applications/terminator.desktop"
        done
        if [ -n "$source" ]; then
            # The entry of the system, started by the wrapper
            WRAPPER_PATH="$wrapper" MARK="$mark" awk '
                /^Exec=terminator/ { sub(/^Exec=terminator/, ""); print "Exec=\"" ENVIRON["WRAPPER_PATH"] "\"" $0; next }
                { print }
                /^\[Desktop Entry\]/ { print ENVIRON["MARK"] }' "$source" > "$terminator_entry"
        fi
    fi
    echo "On Wayland, Terminator will run through XWayland, which the work mode needs; if it is open, close all of its windows and open it again"
}

xwayland_off() {
    [ -e "$wrapper" ] || return 0
    local before
    before=$(sed -n 's/^# before: //p' "$wrapper")
    if [ -n "$before" ] && [ "$(gsettings get "$shortcut" exec 2>/dev/null | tr -d "'")" = "$wrapper" ]; then
        gsettings reset "$shortcut" exec || true
        [ "$(gsettings get "$shortcut" exec | tr -d "'")" = "$before" ] ||
            gsettings set "$shortcut" exec "$before" || true
    fi
    rm -f "$wrapper"
    if [ -e "$terminator_entry" ] && grep -qx "$mark" "$terminator_entry"; then
        rm -f "$terminator_entry"
    fi
}

if [ -n "$uninstall" ]; then
    xwayland_off
    systemctl --user disable --now tws-autosave.timer >/dev/null 2>&1 || true
    rm -f "$units/tws-autosave.service" "$units/tws-autosave.timer" "$entry" "$login"
    systemctl --user daemon-reload >/dev/null 2>&1 || true
    if [ -L "$command" ] && [ "$(readlink -f "$command")" = "$here/tws.py" ]; then
        rm -f "$command"
    elif [ -e "$command" ] || [ -L "$command" ]; then
        echo "Left $command alone: it does not belong to this folder"
    fi
    plugin_setting remove
    rm -f "$plugin"
    reload_terminator >/dev/null
    echo "Removed. The plugin stops for good when Terminator is restarted."
    saves="${XDG_STATE_HOME:-$HOME/.local/state}/terminator-workspace"
    if [ -d "$saves" ]; then
        echo "Your saves are still in $saves; delete it if you do not need them."
    fi
    exit 0
fi

check

mkdir -p "$(dirname "$plugin")"
cp "$here/plugin/terminator_workspace.py" "$plugin"
echo "The plugin was copied to $(dirname "$plugin")/"
plugin_setting add
if [ -n "$(reload_terminator)" ]; then
    echo "Terminator has read its settings again; the plugin starts when you open a new tab or split"
fi

python3 -c 'import gi; gi.require_version("Wnck", "3.0")' 2>/dev/null ||
    echo "Note: the work mode needs gir1.2-wnck-3.0 (sudo apt install gir1.2-wnck-3.0)"
python3 -c 'import gi; gi.require_version("AyatanaAppIndicator3", "0.1")' 2>/dev/null ||
    python3 -c 'import gi; gi.require_version("AppIndicator3", "0.1")' 2>/dev/null ||
    echo "Note: the icon in the top bar needs gir1.2-ayatanaappindicator3-0.1 (sudo apt install gir1.2-ayatanaappindicator3-0.1)"
command -v tmux >/dev/null ||
    echo "Note: without tmux, no tmux sessions can be saved or restored (sudo apt install tmux)"

[ -z "$plugin_only" ] || exit 0

mkdir -p "$(dirname "$command")" "$(dirname "$entry")"
chmod +x "$here/tws.py"
ln -sfn "$here/tws.py" "$command"
cat > "$entry" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Terminator Workspace
Comment=Switch between, save and restore Terminator workspaces
Comment[zh_TW]=快速切換、儲存與還原 Terminator 工作區
Exec=python3 "$here/tws.py"
Icon=utilities-terminal
Categories=Utility;
DESKTOP
echo "The tws command and the application entry are installed"
case ":$PATH:" in
    *":$(dirname "$command"):"*) ;;
    *) echo "Note: $(dirname "$command") is not in PATH; if tws is not found after you log in again, add it" ;;
esac

if systemctl --user show-environment >/dev/null 2>&1; then
    mkdir -p "$units"
    cat > "$units/tws-autosave.service" <<UNIT
[Unit]
Description=Save the Terminator workspace if it changed

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 "$here/tws.py" autosave
TimeoutStartSec=60
UNIT
    cat > "$units/tws-autosave.timer" <<UNIT
[Unit]
Description=Save the Terminator workspace every 5 minutes

[Timer]
OnCalendar=*:0/5
AccuracySec=15s

[Install]
WantedBy=timers.target
UNIT
    systemctl --user daemon-reload
    systemctl --user enable --now tws-autosave.timer
    echo "Autosave is on (every 5 minutes, written only if something changed)"
else
    echo "Note: there are no systemd user services, so nothing is saved automatically; saving by hand works"
fi

xwayland_on

if [ "$autostart" = ask ] && [ -t 0 ]; then
    # Enter keeps what is set now
    if [ -e "$login" ]; then current=yes hint="Y/n"; else current=no hint="y/N"; fi
    read -r -p "Start at login, with only the icon in the top bar? [$hint] " answer || answer=
    case "$answer" in
        [Yy]*) autostart=yes ;;
        [Nn]*) autostart=no ;;
        *) autostart=$current ;;
    esac
fi
if [ "$autostart" = ask ] && [ -e "$login" ]; then autostart=yes; fi  # bring it up to date
case "$autostart" in
    yes)
        mkdir -p "$(dirname "$login")"
        sed 's/^Exec=.*/& gui --hidden/' "$entry" > "$login"
        echo "It starts at login, with only the icon in the top bar (to stop that: ./install.sh --no-autostart)" ;;
    no)
        rm -f "$login"
        echo "The dashboard does not open at login (to change that: ./install.sh --autostart)" ;;
esac
