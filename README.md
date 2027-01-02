# Terminator Workspace

English | [繁體中文](README.zh-TW.md)

Terminator Workspace is a workspace manager for the [Terminator](https://github.com/gnome-terminator/terminator) terminal emulator. It provides fast switching between windows, and saves and restores complete workspaces, including windows, tabs, split layouts, tmux sessions, Claude Code, Antigravity CLI (`agy`) and Codex CLI conversations, and custom startup commands.

![Work mode](docs/work-en.png)

## Features

- **Fast switching**: View all running windows, tabs and panes in a single list. Selecting an entry brings up the corresponding Terminator window and gives it the input focus. The list highlights the current selection and indicates whether Claude Code, agy and Codex are busy or idle.
- **Workspace save and restore**: Preserves window names, tabs, split ratios and working directories. Restoring rebuilds tmux windows and panes, and resumes conversations with `claude --resume`, `agy --conversation` and `codex resume`.
- **Save editing**: Rename, split, add or delete items directly in a save, or drag running windows and tabs into it.
- **Custom startup commands**: Each pane supports multiple commands that run in sequence, optionally on a remote host over SSH.
- **Autosave**: Checks the workspace in the background every 5 minutes. Autosaves are stored separately from manual saves and serve as a fallback after an unexpected reboot.
- **Snapshots**: Created automatically before a save is changed, allowing earlier versions to be recovered at any time.
- **Interface**: Available in English and Traditional Chinese, with five color schemes.

## Requirements

| Item | Requirement |
|---|---|
| Operating system | Linux |
| Python | 3.10 or later |
| Terminator | 2.1 |
| Required packages | GTK 3, PyGObject, pycairo, configobj, dbus-python (all dependencies of Terminator, and usually already installed) |
| Optional packages | `tmux`; `gir1.2-wnck-3.0` (required for work mode); `gir1.2-ayatanaappindicator3-0.1` (required for the top bar icon) |

X11 and Wayland desktops are supported. On Wayland, work mode requires Terminator to run through XWayland; see [Work mode on Wayland](#work-mode-on-wayland). All other features are unaffected by this requirement.

The project is developed and tested on Ubuntu 22.04 (GNOME, X11 and Wayland) and has not been verified on other distributions. On Ubuntu and Debian, all dependencies can be installed with:

```bash
sudo apt install git terminator tmux python3-gi python3-gi-cairo gir1.2-gtk-3.0 python3-configobj python3-dbus gir1.2-wnck-3.0 gir1.2-ayatanaappindicator3-0.1
```

## Installation

```bash
git clone https://github.com/icegod2/terminator-workspace.git
cd terminator-workspace
./install.sh
```

The installer verifies all dependencies first. If any are missing, it lists them and exits without modifying any files. All files are installed in the user's home directory; `sudo` is not required.

After installation, **open a new tab or split** in any running Terminator instance to load the plugin. Then run `tws`, or launch “Terminator Workspace” from the application menu. Only an icon in the top bar is displayed after starting; click it to open the main window.

> **Note**: The command and the application entry refer directly to this project folder. Do not delete it after installation. If the folder is moved, run `./install.sh` again.

### Installed components

| Component | Location |
|---|---|
| Terminator plugin | `~/.config/terminator/plugins/`, enabled in the Terminator configuration (the original is backed up as `config.bak.<time>`) |
| `tws` command | `~/.local/bin/` |
| Application entry | `~/.local/share/applications/` |
| Autosave timer | `~/.config/systemd/user/tws-autosave.{service,timer}` |
| Launch at login (optional) | `~/.config/autostart/` |
| Launch Terminator through XWayland on Wayland | `~/.local/bin/tws-terminator`, `~/.local/share/applications/terminator.desktop` and the default terminal setting of GNOME |

### Installer options

| Option | Description |
|---|---|
| `--autostart` | Launch at login with only the top bar icon, without prompting |
| `--no-autostart` | Do not launch at login, without prompting |
| `--plugin-only` | Install the Terminator plugin only |
| `--uninstall` | Remove all installed components and keep the saves |

### Updating

```bash
git pull
./install.sh
```

Restart Terminator Workspace after updating. Plugin updates take effect only after Terminator is restarted.

### Uninstalling

```bash
./install.sh --uninstall
```

This removes all components listed above and **preserves the saves**. To remove the saves as well, delete `~/.local/state/terminator-workspace/`.

## Usage

### Command line

```bash
tws                          # Start in the background with only the top bar icon; if already running, open the main window
tws gui                      # Start and open the main window
tws save                     # Save all Terminator windows, replacing the selected manual save
tws save --name NAME         # Save as a new manual save
tws list [--name NAME]       # Show the contents of a save and the available manual saves
tws restore [N…]             # Restore all windows, or the windows with the given numbers
tws restore --dry-run        # Show the planned actions without performing them
tws list --auto              # Show the autosave (after a reboot, the version preceding it)
tws restore --auto           # Restore the autosave
tws --version                # Show the version
```

The graphical interface provides a backup mode and a work mode, selected at the left of the title bar. It starts in backup mode.

### Work mode

Work mode reduces the main window to a narrow column at the left edge of the screen. The column lists the running windows, tabs and panes, and the selected Terminator window occupies the remaining space to its right.

| Action | Result |
|---|---|
| Click a pane | Shows its window, switches to the corresponding tab and focuses the pane |
| Click a window name | Shows the window and keeps its current tab |
| Click a background tmux session | Opens a new Terminator window attached to the session; the window remains open after leaving work mode |
| Click an arrow | Unfolds or folds a window (folded by default); the button above the list folds or unfolds all windows |

Returning to backup mode or closing the main window restores the original position, size and maximized state of all windows that were moved. Windows moved by the user are left unchanged. If the program terminates unexpectedly, the windows remain on the right.

#### Work mode on Wayland

Wayland does not allow a program to move the windows of another program. The main window and Terminator must therefore run through XWayland. The installer configures this automatically for the main window, the windows restored by this program, and Terminator when opened from the application menu or with `Ctrl+Alt+T`. Programs started inside the terminals are not affected. On an X11 desktop everything runs as usual, so switching between the two desktops does not require reinstalling.

If Terminator was already running during installation, close all of its windows and open it again. To start it in any other way, use `tws-terminator` instead of `terminator`.

With fractional display scaling (such as 125%), text in windows running through XWayland may appear slightly blurred.

### Backup mode

![Backup mode](docs/backup-en.png)

The left side shows the selected manual save, which can be edited. The right side shows the running workspace, which is read-only and refreshed every 2 seconds. The two sides are distinguished by color. Windows are folded by default and can be unfolded by clicking their title.

#### Managing manual saves

- “Save current” stores the running workspace as a new save or replaces the save currently shown.
- The menu above the left side switches between saves. Adjacent buttons rename or delete the selected save.
- If a window cannot be read, for example because the plugin is not loaded or a pane is zoomed, `tws save` preserves the existing save unless a partial save is explicitly requested.

#### Editing a save

| Action | Result |
|---|---|
| Double-click a tab or pane | Opens the settings dialog; “Save” writes the changes immediately |
| Double-click a window name, or click the pencil icon | Renames the window |
| Right-click a pane | Splits it left/right or top/bottom, or deletes it |
| Click “+” in the tab bar or “✕” on a tab | Adds or deletes a tab |
| Click the trash icon | Deletes the window from the save |
| Drag a window from the right side to the left | Adds the window to the save; if it already exists, it can be replaced or added again |
| Drag a tab from the right side onto a window on the left | Adds the tab to that window; if it exists in another window, it can be moved |

Except in the settings dialog, changes are written only after selecting “Apply edits”, and take effect at the next restore. Editing affects the save only, never the running windows.

#### Restoring

“Restore…” selects the save and the windows to restore, and shows the actions planned for each window beforehand. Restoring only opens new windows; existing windows are never closed.

- An existing tmux session is attached; otherwise, it is rebuilt from the save.
- If a Claude Code, agy or Codex conversation is already open elsewhere, or its file no longer exists, only a shell is opened. The same applies if no message has been sent yet, as there is nothing to resume.
- Conversations are resumed without the options they were started with, such as `--model`.

#### Snapshots

A snapshot is created automatically before a save is replaced, edited or deleted. “Snapshots…” compares a snapshot with the current save, and can replace the current save with it or add it as a new manual save. Named snapshots are never deleted automatically.

#### Custom startup commands

- Commands run in sequence within the same shell, so `cd`, `export` and activated virtual environments apply to all subsequent commands.
- Each command starts after the previous one has finished. Long-running commands should therefore be placed last.
- If a command fails, execution stops and the remaining commands are listed.
- When an SSH host is set, all commands run on the remote host. The host can be given as `user@server`, a name from `~/.ssh/config`, or `ssh://user@server:2222`. The remote host requires `bash` and `base64`.
- The foreground program is recorded for reference when saving, but is not run on restore unless confirmed by the user. SSH connections are not re-established automatically.

### Top bar icon

![Top bar icon](docs/tray-en.png)

When started, the program displays only an icon in the top bar of the desktop and does not open the main window. The menu of the icon opens the main window, switches to a running window, saves, restores and quits the program. Switching to a window from the menu does not change its position or size. On Wayland, the same requirement applies as for work mode.

After the main window is closed, the program continues to run in the top bar. To end it, select “Quit” in the menu of the icon. The icon can be disabled in the settings; closing the main window then ends the program.

Ubuntu supports the icon by default. Other GNOME desktops require the AppIndicator extension. If the desktop does not support it, or if it is disabled in the settings, the main window opens at start and closing it ends the program.

### Settings

![Settings](docs/settings-en.png)

The gear button at the right of the title bar configures the interface language (English or Traditional Chinese) and the color scheme (Nord, Dracula, Gruvbox, Solarized Dark or Catppuccin), as well as whether the top bar icon is shown, and displays the version. Changes take effect immediately and are saved automatically. On first start, the language follows the system locale and the color scheme is Nord.

## Storage

Manual saves and autosaves are stored in separate files and do not affect each other:

| | Manual saves | Autosave |
|---|---|---|
| Written | On “Save current”, `tws save`, applied edits or a recovered snapshot | Checked in the background every 5 minutes, written only when changed |
| Purpose | Long-term storage of workspaces | Fallback after an unexpected reboot |
| Restore | `tws restore [--name NAME]` | `tws restore --auto` |
| History | Last 50 snapshots | Last 50 snapshots, plus the versions preceding the last 10 reboots |

- **Change detection**: Covers windows, tabs, splits, names, working directories, tmux structure, and Claude Code, agy and Codex conversations. Window size and position, automatic titles, other running programs and conversation content are ignored.
- **After a reboot**: The last autosave preceding the reboot is retained, and the main window offers to restore it.
- **Suspension**: Autosave is suspended while any window cannot be read and for 2 minutes after a restore. The latest result is shown at the bottom of the main window and in the last line of `tws list`.

## Troubleshooting

| Problem | Solution |
|---|---|
| “has not loaded the plugin” is shown | Open a new tab or split in the affected Terminator instance. If the problem persists, enable `TerminatorWorkspace` under “Preferences → Plugins” in Terminator, or restart Terminator |
| The `tws` command is not found | Ensure that `~/.local/bin` is included in `PATH`; logging in again is usually sufficient |
| “Work” cannot be selected | Hover over the button to display the reason. Work mode requires X11 or XWayland, and `gir1.2-wnck-3.0` |
| “This Terminator runs on Wayland” is displayed | Run `./install.sh`, then close all windows of that Terminator and open it again |
| Work mode does not switch to the selected tab | The plugin is outdated. Run `./install.sh --plugin-only` and restart Terminator |
| Autosave does not run | Check the result at the bottom of the main window, or inspect the timer with `systemctl --user status tws-autosave.timer` |

## Security and privacy

- All data is stored locally. The program itself makes no network connections; only SSH commands configured by the user connect to remote hosts.
- Saves contain working directories, window names, Claude Code, agy and Codex conversation IDs, and custom commands. File permissions restrict access to the owner.
- Custom commands are stored in plain text. **Do not include passwords or keys in them.**
- The program neither requests nor stores SSH passwords.
- The Terminator plugin only exposes the window structure and switches between panes. It cannot be used to execute commands.

## How it works

The plugin reads the window structure and the PID of each terminal within Terminator, and provides them through a Unix socket accessible only to the owner. A second socket accepts only requests to switch to a pane. The main program matches PIDs and ttys against the state of tmux, Claude Code (`~/.claude/sessions`), agy and Codex (the lock files in `~/.gemini/antigravity-cli/presence` and `~/.codex/thread-writer-locks` that a process holds open); it does not parse terminal output.

Data is stored in `~/.local/state/terminator-workspace/`:

| Path | Contents |
|---|---|
| `current.json`, `saves/` | Manual saves |
| `active` | The selected manual save |
| `auto.json` | Autosave |
| `snapshots/` | Snapshots |
| `settings.json` | Language, color scheme and top bar icon |
| `tws.log` | Messages and errors when started from a terminal |
| `run/` | Configuration and scripts generated for a restore; removed by a later restore once the corresponding Terminator has exited |

## Known limitations

- Terminator does not display the name of a single tab. Windows with only one tab therefore show no tab name after a restore.
- When a tmux session is rebuilt, only Claude Code, agy, Codex and custom commands are started. Other programs and the scrollback are not restored. Custom commands can be assigned only to the pane that was visible when saving.
- tmux sessions not attached to any window are not included in saves.
- The state of remote SSH hosts, and tmux servers on other sockets (`tmux -L` or `-S`), cannot be detected.
- Since version 0.180, Codex by default manages all conversations in a shared background server, which does not reveal which terminal has which conversation open. Only the working directory can then tell: a conversation is recorded if there is a single Codex in that directory and the server holds a single conversation for it; otherwise a warning is shown and nothing is recorded. As the server keeps closed conversations, this usually fails once several have been opened in the same directory. For reliable results, start `codex --no-daemon`, or add `daemon_auto_start = false` to `[features]` in `~/.codex/config.toml`. The latter takes effect once the server has ended, for example after a reboot, and disables features that depend on it, such as remote control. As restoring does not pass on `--no-daemon`, the latter is recommended. This program never changes the settings of Codex.
- `~/.claude/sessions`, `~/.gemini/antigravity-cli` and `~/.codex` are internal formats of these programs and may require adjustments after updates. Support for agy and Codex was verified with versions 1.6.7 and 0.180.0.
- Shell history is not saved. Split ratios are currently view-only, and new splits are always divided equally.

## Development

### Adding support for other programs

Add a subclass of `Provider` in `tws/providers/` and include it in `PROVIDERS` in `__init__.py`:

| Method | Purpose |
|---|---|
| `collect` | Reads the global state once per update |
| `detect` | Determines whether a terminal is running the program and returns the data to save |
| `icon`, `title`, `describe`, `status`, `fields` | Define how the program is displayed and edited in the graphical interface |
| `validate`, `identity` | Validate the data and identify the same item in subsequent saves |
| `launch` | Generates the command to run on restore |

Only one provider with `group = "main"` can be assigned to a terminal.

### Localization and versioning

Interface texts are written in Chinese and wrapped in `tr()`. English translations are defined in `tws/english.py`, and the tests fail if a translation is missing. Color schemes are defined in `THEMES` in `tws/theme.py`, and the version in `tws/__init__.py`.

### Testing

```bash
python3 -m unittest discover tests        # Run all tests (about one minute)
python3 -m unittest tests.test_tws        # Run the logic tests only
python3 -m unittest tests.test_ui         # Run the interface tests only
```

The interface tests operate the graphical interface with simulated mouse and keyboard events on a separate virtual display. They use fictitious data only and do not affect existing saves, running windows or the desktop.

The interface tests require `xvfb` and `libxtst6`, and are skipped if these are not installed. To observe the tests, install `xserver-xephyr` and run:

```bash
TWS_TEST_VISIBLE=1 python3 -m unittest tests.test_ui
```

## License

This project is released under the [MIT License](LICENSE).

It is developed independently and is not affiliated with or endorsed by the Terminator project or its developers.
