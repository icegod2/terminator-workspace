#!/bin/bash
# Install the Terminator plugin, the wsdash command and a desktop entry.
# Everything goes into the user's home; run it again after an update.
set -e
here=$(dirname "$(readlink -f "$0")")
config_dir="${XDG_CONFIG_HOME:-$HOME/.config}/terminator"

mkdir -p "$config_dir/plugins"
cp "$here/plugin/workspace_dashboard.py" "$config_dir/plugins/"
echo "外掛已複製到 $config_dir/plugins/"

python3 - "$config_dir/config" <<'PY'
import os, shutil, sys, time
from configobj import ConfigObj
path, name = sys.argv[1], "WorkspaceDashboard"
exists = os.path.exists(path)
config = ConfigObj(path if exists else None, encoding="utf-8", interpolation=False)
section = config.setdefault("global_config", {})
enabled = section.get("enabled_plugins",
                      ["LaunchpadBugURLHandler", "LaunchpadCodeURLHandler", "APTURLHandler"])
enabled = [enabled] if isinstance(enabled, str) else list(enabled)
if name in enabled:
    print("外掛先前已啟用")
else:
    if exists:
        backup = f"{path}.bak.{time.strftime('%Y%m%d-%H%M%S')}"
        shutil.copy2(path, backup)
        print(f"原設定已備份到 {backup}")
    section["enabled_plugins"] = [e for e in enabled if e] + [name]
    config.filename, config.indent_type = path, "  "
    config.write()
    print("已在 Terminator 設定中啟用外掛")
PY

# Running instances must learn about it, or they write their old settings back
python3 - <<'PY' || true
import dbus
bus = dbus.SessionBus()
for name in map(str, bus.list_names()):
    if name.startswith("net.tenshu.Terminator2"):
        bus.get_object(name, "/net/tenshu/Terminator2").reload_configuration(dbus_interface=name)
        print("執行中的 Terminator 已重新載入設定；開一個新分頁或分割後，外掛就會啟動")
PY

if [ "$1" != "--plugin-only" ]; then
    mkdir -p "$HOME/.local/bin" "$HOME/.local/share/applications"
    chmod +x "$here/wsdash.py"
    ln -sfn "$here/wsdash.py" "$HOME/.local/bin/wsdash"
    cat > "$HOME/.local/share/applications/local.workspace.Dashboard.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Workspace Dashboard
Comment=檢視、編輯、儲存與還原 Terminator 工作區
Exec=python3 "$here/wsdash.py"
Icon=utilities-terminal
Categories=Utility;
DESKTOP
    echo "已安裝 wsdash 指令與應用程式捷徑"

    units="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
    mkdir -p "$units"
    cat > "$units/wsdash-autosave.service" <<UNIT
[Unit]
Description=Save the Terminator workspace if it changed

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 "$here/wsdash.py" autosave
TimeoutStartSec=60
UNIT
    cat > "$units/wsdash-autosave.timer" <<UNIT
[Unit]
Description=Save the Terminator workspace every 5 minutes

[Timer]
OnCalendar=*:0/5
AccuracySec=15s

[Install]
WantedBy=timers.target
UNIT
    systemctl --user daemon-reload
    systemctl --user enable --now wsdash-autosave.timer
    echo "已啟用自動儲存（每 5 分鐘，有變動才寫入）"
fi
