# Terminator Workspace

English | [繁體中文](README.zh-TW.md)

Work with many [Terminator](https://github.com/gnome-terminator/terminator) windows from one place. Pick a window, tab or pane from a list and use it right away, without searching through windows that look alike. The whole workspace, with its splits, tmux sessions, Claude Code conversations and start commands, can be saved and brought back after a reboot.

![Work mode](docs/work-en.png)

- **Switch quickly**: the list stays on the left, and the real Terminator window you click appears beside it with the right tab and pane, ready for typing. What you chose is highlighted, so you can always tell where you are, and the list shows which Claude is busy or idle
- **Save and restore**: window names, tabs, split ratios and directories. tmux sessions are rebuilt with their windows and panes, and Claude Code picks up the same conversation with `claude --resume`
- **Edit a save directly**: rename, split, add or delete, or drag a running window into it
- **Start commands**: each pane can run several commands one after another, also on a remote host over SSH
- **Autosave**: checks every 5 minutes in the background, apart from your manual saves, so there is a fallback after an unexpected reboot
- **Snapshots**: one is kept before every change, and you can go back to it at any time
- English and Chinese interface, five color schemes

## Requirements

- Linux, Python 3.10 or later, Terminator 2.1
- GTK 3, PyGObject, pycairo, configobj and dbus-python: Terminator itself needs them, so they are usually there already
- Optional: `tmux`. The work mode needs an X11 desktop and `gir1.2-wnck-3.0`; it is not available on Wayland

Developed and tested on Ubuntu 22.04 (GNOME, X11). Other distributions have not been tested. On Ubuntu or Debian, this installs everything:

```bash
sudo apt install git terminator tmux python3-gi python3-gi-cairo gir1.2-gtk-3.0 python3-configobj python3-dbus gir1.2-wnck-3.0
```

## Installation

```bash
git clone https://github.com/icegod2/terminator-workspace.git
cd terminator-workspace
./install.sh
```

No `sudo` is needed; everything goes into your home directory. The installer checks the requirements first and lists what is missing, so it never stops halfway. The command and the application entry use this folder directly, so keep it after the installation. If you move it, run `./install.sh` again.

Then **open a new tab or split** in the running Terminator, which starts the plugin, and run `tws` or open “Terminator Workspace” from the application menu.

What is installed:

| What | Where |
|---|---|
| Terminator plugin | `~/.config/terminator/plugins/`, and enabled in Terminator's settings (which are copied to `config.bak.<time>` first) |
| `tws` command | `~/.local/bin/` |
| Application entry | `~/.local/share/applications/` |
| Autosave timer | `~/.config/systemd/user/tws-autosave.{service,timer}` |
| Opening at login (optional) | `~/.config/autostart/`; the installer asks, or use `--autostart` or `--no-autostart` |

### Updating

```bash
git pull
./install.sh
```

Then reopen the dashboard. Terminator has to be restarted as well before it uses a new version of the plugin.

### Uninstalling

```bash
./install.sh --uninstall
```

This removes everything in the table above but **keeps your saves**. If you do not need those either, delete `~/.local/state/terminator-workspace/`.

## Usage

```bash
tws                          # open the dashboard
tws save                     # save all Terminator windows, replacing the chosen manual save; can be bound to a key
tws save --name NAME         # make a new save
tws list [--name NAME]       # show what a save holds, and which manual saves there are
tws restore [N…]             # open all windows, or those with these numbers
tws restore --dry-run        # only show what would be done
tws list --auto              # the autosave; after a reboot, the one from before it
tws restore --auto           # restore the autosave
```

The left of the title bar switches between two modes; the dashboard always starts in the backup mode. Below it, the backup mode has a line of buttons: Save current, Restore… and Snapshots…, as well as Undo edits and Apply edits.

### Work mode

The dashboard becomes a narrow column on the left of the screen. It lists the running windows, tabs and panes, and whether Claude is busy or idle.

- **Click a pane**: the real Terminator window moves to the right and fills the remaining space, with that tab open and that pane focused, ready for typing. Clicking the name of a window keeps its current tab. The arrow folds a window; the button above the list folds or unfolds all of them.
- **Background tmux**: sessions that are not shown in any window. Clicking one opens a new Terminator window on it, which stays open when you leave the work mode.
- **Going back to the backup mode or closing the dashboard** returns the windows that were moved to their old position, size and maximized state. Windows you have moved away yourself are left alone.
- When you click the dashboard after using another program, the window on the right comes to the front with it.

If the dashboard ends unexpectedly, the windows stay on the right.

### Backup mode

![Backup mode](docs/backup-en.png)

The two sides have different colors: the save, which can be edited, is on the left, and what is running, which is read-only, is on the right (sage green and ice blue in the default scheme, Nord).

- **Manual saves**: there can be several. “Save current” makes a new one with a name of its own or replaces the one shown. The menu above the left side chooses which one to show, edit and restore; next to it are buttons to rename or delete it. A snapshot is kept before deleting. The restore dialog can also choose another save.
- **The left side** is the chosen save. Double-click a tab or a pane to edit it. Windows are folded at first on both sides; click a title to unfold one, or use the button above to unfold or fold all. Double-click the name of a window, or click the pencil, to rename it. The edit dialog changes the tab name and all settings, and “Save” writes them at once. Right-click a pane to split it left/right or top/bottom, or to delete it (its neighbor fills the space). The “+” in the tab bar adds a tab and the “✕” on a tab deletes it (with only one tab left, the whole window); the trash can deletes a window from the save. Renaming, splitting, adding and deleting directly in the view are written only when you press “Apply edits”. All of this takes effect with the next restore.
- **The right side** is what is running, read-only, updated every 2 seconds. Drag a window (by its title or a pane) to the left to add only that window to the save; if the save already has it, you are asked whether to replace it or add another. Drag the name of a tab onto a window on the left to add only that tab; if another window of the save has it, you can move it. To reach a window out of sight, hold the drag at the upper or lower edge and the column scrolls. Press “Apply edits” to write the result.
- **Restore** only opens new windows and never closes any. In its dialog, click a window to choose it or not, or use “All” and “None”. Each window is folded; double-click it or click the arrow for the details, and ⚠ with a number marks those with notes. An existing tmux session is attached; if a Claude conversation is open elsewhere or its file is gone, only a shell is opened.
- **Snapshots** are made automatically before a save is replaced, edited or deleted. One can replace the current save or be added as a new one. Those you have named are never deleted automatically.
- **Custom commands**: there can be several. They run one after another in the same shell, so `cd`, `export` or activating a venv counts for those that follow, and you end up in that shell. A command starts only when the one before has ended, so put one that does not end by itself last. If one fails, the rest is not run and is listed.
- **SSH**: with a host, all commands run on the remote side and you stay there; without commands it only connects. Use `user@server`, a name from `~/.ssh/config` or `ssh://user@server:2222`. Passwords are not stored; ssh asks in the pane when it needs one. The remote side needs `bash` and `base64`.
- Custom commands only ever come from what you typed or accepted with a button. The program in the foreground is noted when saving, but it is never rerun by itself, and ssh never reconnects by itself.

If a window cannot be read (for example because the plugin is not loaded or a pane is zoomed), `save` leaves the existing save alone unless you explicitly choose to save only a part.

### Settings

![Settings](docs/settings-en.png)

The gear on the right of the title bar chooses the language (English or Chinese) and the color scheme (Nord by default; also Dracula, Gruvbox, Solarized Dark and Catppuccin). Both take effect at once and are remembered; at first the language is that of the system. It also shows the version, as does `tws --version`. The messages of the `tws` command use the same language.

## Manual saves and the autosave

They are separate files and do not affect each other:

| | Manual saves | Autosave |
|---|---|---|
| Written | by “Save current”, `tws save`, applying edits, or going back to a snapshot | checked every 5 minutes in the background, written only if something changed |
| Purpose | the copy shown on the left of the dashboard, kept for good | a fallback after an unexpected reboot |
| Restore | `tws restore [--name NAME]` | `tws restore --auto` |
| History | the last 50 snapshots | another 50 snapshots, and the versions from before the last 10 reboots |

What counts as a change for the autosave: windows, tabs, splits, names, directories, the structure of tmux, or Claude sessions. The size and position of windows, automatic titles, other running programs and the content of conversations do not.

After a reboot, the last autosave from before it is set aside, and the dashboard asks at the top whether to restore it. tmux sessions are rebuilt with their windows, splits, directories and the Claude conversation of each pane.

Nothing is saved automatically while a window cannot be read, nor within 2 minutes after a restore. The bottom of the dashboard and the last line of `tws list` show the result of the last autosave.

## Troubleshooting

- **“has not loaded the plugin”**: open a new tab or split in that Terminator. If that does not help, tick `TerminatorWorkspace` under “Preferences → Plugins” in Terminator, or restart it.
- **The `tws` command is not found**: `~/.local/bin` is not in your `PATH`. Logging in again usually adds it; the application menu works as well.
- **“Work” cannot be chosen**: hold the pointer over the button to see why. It needs an X11 desktop (choose “Ubuntu on Xorg” when you log in) and `gir1.2-wnck-3.0`.
- **The work mode does not open the chosen tab**: the plugin is too old. Run `./install.sh --plugin-only` and restart Terminator.
- **Nothing is saved automatically**: the bottom of the dashboard shows the last result, and `systemctl --user status tws-autosave.timer` shows the timer.

## Security and privacy

- All data stays on your computer. The program itself makes no network connections; only the SSH commands you set up do.
- Saves hold directories, window names, Claude session ids and the commands you typed, and can be read only by your account. **Do not put passwords or keys into custom commands**: they are stored as plain text.
- SSH passwords are neither asked for nor stored by the program.
- The plugin only tells the structure of the windows and switches to a pane. It cannot be used to run commands.

## How it works

The plugin reads the structure of the windows and the PID of each terminal inside Terminator and offers them on a private Unix socket. Another socket accepts only which pane to switch to. Neither can run commands. PIDs and ttys are then matched with tmux and Claude Code (`~/.claude/sessions`); nothing is guessed from the text on the screen.

The data is in `~/.local/state/terminator-workspace/` and can be read only by you: `current.json` and `saves/` (manual), `active` (which one is chosen), `settings.json` (language and colors), `auto.json` (autosave), `snapshots/`, and `run/` (settings and scripts made for a restore, removed after Terminator has ended).

## Limitations

- Terminator does not show the name of a single tab, so a window with only one tab shows no tab name after a restore.
- When tmux is rebuilt, programs other than Claude and your custom commands are not run again, and the scrollback does not come back. Custom commands can only be set for the pane that was shown when saving.
- Background tmux sessions without a window are not saved.
- The remote side of ssh cannot be seen, nor can tmux on another socket (`tmux -L` or `-S`).
- `~/.claude/sessions` is an internal format of Claude Code and may need adjusting after an update of it.
- Shell history is not stored. Split ratios can only be viewed for now; both sides of a new split get half.

## Development

### Supporting other programs

Add a subclass of `Provider` in `tws/providers/` and list it in `PROVIDERS` in `__init__.py`:

| Method | Purpose |
|---|---|
| `collect` | read the global state once per update |
| `detect` | tell whether a terminal runs this program, and return what to save |
| `icon`, `title`, `describe`, `status`, `fields` | how it is shown and edited in the dashboard |
| `validate`, `identity` | check the data; recognize the same item at the next save |
| `launch` | the command to run on a restore |

Of those with `group = "main"`, a terminal can have only one.

### Texts and version

Texts in the program are written in Chinese and wrapped in `tr()`; `tws/english.py` holds the English ones, and a test fails if one is missing. The color schemes are `THEMES` in `tws/theme.py`, and the version is in `tws/__init__.py`.

### Tests

```bash
python3 -m unittest discover tests        # all, about a minute
python3 -m unittest tests.test_tws     # only the logic, a few seconds
python3 -m unittest tests.test_ui         # only the interface
```

`tests/test_ui.py` operates the interface with real mouse and keyboard events on a virtual screen of its own: clicks, double clicks, dragging, renaming, applying, and the choices before a restore. It uses only invented data and never touches your saves, running windows or mouse.

The tests run in the background without showing a window. They need `xvfb` and `libxtst6` (`sudo apt install xvfb`) and are skipped without them. To watch them at work:

```bash
TWS_TEST_VISIBLE=1 python3 -m unittest tests.test_ui   # needs xserver-xephyr
```

## License

[MIT](LICENSE)

This is an independent project. It is not part of Terminator and not affiliated with its developers.
