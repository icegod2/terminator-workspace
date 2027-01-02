"""The look of the dashboard: a terminal, in one of the well-known color schemes."""


def _colors(bg, raised, line, text, main, dim, accent, info, red, saved, saved_bg):
    return dict(bg=bg, raised=raised, line=line, text=text, main=main, dim=dim,
                accent=accent, info=info, red=red, saved=saved, saved_bg=saved_bg)


# main: what can be pressed or is running; accent: names, edits and busy ones;
# saved: the side of the save, which must not look like the running one
THEMES = {
    # In their published colors; those too dark to be read
    # on their background are a little lighter here
    "nord": ("Nord", _colors(
        "#2e3440", "#3b4252", "#4c566a", "#e5e9f0", "#88c0d0", "#99b3cd",
        "#ebcb8b", "#c4a7bf", "#d9a2a7", "#a3be8c", "#363e45")),
    "dracula": ("Dracula", _colors(
        "#282a36", "#2f3241", "#44475a", "#f8f8f2", "#50fa7b", "#919cbf",
        "#ffb86c", "#8be9fd", "#ff6d6d", "#bd93f9", "#323144")),
    "gruvbox": ("Gruvbox", _colors(
        "#282828", "#32302f", "#504945", "#ebdbb2", "#b8bb26", "#a89984",
        "#fe8019", "#8ec07c", "#fc6c5b", "#83a598", "#2e3130")),
    "solarized": ("Solarized Dark", _colors(
        "#002b36", "#073642", "#586e75", "#eee8d5", "#91a319", "#8d9d9e",
        "#bc9519", "#3faaa2", "#e87a78", "#4fa1db", "#033241")),
    "catppuccin": ("Catppuccin", _colors(
        "#1e1e2e", "#262637", "#45475a", "#cdd6f4", "#cba6f7", "#a6adc8",
        "#fab387", "#89b4fa", "#f38ba8", "#94e2d5", "#262c3a")),
}
current = "nord"

CSS = """
window, dialog, messagedialog, .background, paned, scrolledwindow, viewport {
  background-color: @bg; background-image: none; color: @text; }
window *, dialog *, messagedialog *, tooltip * { font-family: "DejaVu Sans Mono", "Noto Sans Mono CJK TC", monospace; font-size: 13px; }
decoration { border-radius: 0; }

headerbar, .titlebar { background: @bg; color: @main; border: none; border-radius: 0;
  border-bottom: 1px solid @line; box-shadow: none; }
headerbar .title { color: @main; font-weight: bold; }
headerbar .subtitle { color: @dim; font-size: 11px; }

button { background-image: none; background-color: @bg; color: @main; border: 1px solid @line;
  border-radius: 0; box-shadow: none; text-shadow: none; -gtk-icon-shadow: none; padding: 4px 12px; }
/* Before the states below, which have the same weight and must win */
.side-saved button { color: @saved; border-color: alpha(@saved, .42); }
.band button, .side-saved .card button { background-color: transparent; }
button:hover { background-color: alpha(@main, .14); border-color: @main; }
button:active, button:checked { background-color: alpha(@main, .26); }
button:focus { border-color: @accent; }
button:disabled, button:disabled label { color: alpha(@dim, .55); border-color: alpha(@line, .7); }
button.suggested-action:not(:disabled) { background-color: @accent; border-color: @accent; }
button.suggested-action:not(:disabled) label { color: @bg; font-weight: bold; }
button.flat, headerbar button.titlebutton { border-color: transparent; }
/* The list of the work mode is narrow */
headerbar button.titlebutton, headerbar button.narrow { padding: 4px 7px; }
button.large { padding: 7px 16px; font-size: 14px; }
button.large label { font-size: 14px; }

entry { background-image: none; background-color: @raised; color: @text; caret-color: @accent;
  border: 1px solid @line; border-radius: 0; box-shadow: none; min-height: 26px; }
entry:focus { border-color: @accent; }
entry image { color: @dim; }
entry selection, label selection, textview text selection { background-color: @accent; color: @bg; }

paned > separator { background-image: none; background-color: @line; background-clip: content-box;
  min-width: 1px; min-height: 1px; }
scrollbar, scrollbar trough { background-color: transparent; border: none; }
scrollbar slider { background-color: @line; border-radius: 0; }
scrollbar slider:hover { background-color: @dim; }

.tools { padding: 8px 12px; border-bottom: 1px solid @line; }
.stats { padding: 8px 12px; border-bottom: 1px solid @line; }
.tile { padding: 2px 10px; border: 1px solid @line; }
.tile .number { font-weight: bold; color: @main; }
.tile.zero .number, .tile.zero .caption { color: @dim; }
.tile.agy .number { color: @info; } .tile.codex .number { color: @text; }
.tile.claude .number, .tile.busy .number { color: @accent; }
.caption { color: @dim; }

.column { font-weight: bold; color: @accent; }
.heading { font-weight: bold; color: @accent; }
/* GTK starts it 24 pixels wide, so the sides must stay below that */
.drag-icon { padding: 4px 10px; border: 1px solid @accent; background-color: @raised; }
.drop-zone:drop(active) { box-shadow: inset 0 0 0 2px @accent; }
.band { padding: 5px 12px; background-color: alpha(@main, .2); border-bottom: 2px solid @main; }
.band .column { padding: 3px 10px; margin-right: 8px; background-color: @main; color: @bg; }
.side-saved { background-color: @saved_bg; }
.side-saved .band { background-color: alpha(@saved, .2); border-bottom-color: @saved; }
.side-saved .band .column { background-color: @saved; }
.side-saved viewport, .side-saved scrolledwindow { background-color: transparent; }
.side-saved .card, .side-saved notebook > header { border-color: alpha(@saved, .42); }
.side-saved .pane { background-color: alpha(@saved, .05); border-color: alpha(@saved, .42); }
.side-saved .arrow, .side-saved notebook > header tab:checked { color: @saved; }
.side-saved button:hover:not(.selected) { background-color: alpha(@saved, .14); border-color: @saved; }
.side-saved .close-tab:hover:not(.selected) { color: @red; border-color: @red; }
.card { border: 1px solid @line; }
.card.drop-target { border-color: @accent; background-color: alpha(@accent, .14); }
.card.current { border-color: @accent; }
.work-tab { color: @main; margin-top: 4px; }
.card-head { padding: 2px 4px; min-height: 34px; }
.fold { padding: 4px 8px; }
.arrow { color: @main; font-size: 17px; }
notebook, notebook > stack, notebook > header { background: transparent; border: none; box-shadow: none; }
notebook > header { border-bottom: 1px solid @line; padding: 0 6px; }
notebook > header tab { background: transparent; color: @dim; padding: 3px 12px; min-height: 22px;
  border: none; border-bottom: 2px solid transparent; box-shadow: none; }
notebook > header tab:hover { color: @main; }
notebook > header tab:checked { color: @main; border-bottom-color: @accent; }

.close-tab { padding: 0 2px; margin-left: 6px; min-height: 18px; min-width: 18px; color: @dim; }
.close-tab:hover { color: @red; border-color: @red; }

.pane { background-color: @raised; padding: 6px 12px; border: 1px solid @line; }
.pane.claude { border-left: 3px solid @accent; }
.pane.agy { border-left: 3px solid @info; }
.pane.codex { border-left: 3px solid @text; }
.pane.tmux { border-left: 3px solid @main; }
.pane.command { border-left: 3px solid @info; }
.pane.shell { border-left: 3px solid @dim; }
.pane:hover { background-color: alpha(@main, .09); }
.pane.fixed:hover { background-color: @raised; border-color: @line; }
.pane.fixed.claude:hover { border-left-color: @accent; }
.pane.fixed.agy:hover { border-left-color: @info; }
.pane.fixed.codex:hover { border-left-color: @text; }
.pane.fixed.tmux:hover { border-left-color: @main; }
.pane.fixed.command:hover { border-left-color: @info; }
.pane.fixed.shell:hover { border-left-color: @dim; }
.pane.selected { border-color: @accent; background-color: alpha(@accent, .14); }
.icon.claude { color: @accent; } .icon.tmux { color: @main; }
.icon.agy { color: @info; } .icon.codex { color: @text; } .icon.command { color: @info; } .icon.shell { color: @dim; }
.path { color: @dim; font-size: 12px; }

.theme { padding: 6px 10px; }
.theme:checked { border-color: @accent; }
.about { font-size: 12px; }

.chip { font-size: 11px; font-weight: bold; padding: 1px 7px; }
.chip.ok { color: @main; background-color: alpha(@main, .15); }
.chip.busy { color: @bg; background-color: @accent; }
.chip.off { color: @dim; background-color: alpha(@dim, .16); }
.chip.bad { color: @red; background-color: alpha(@red, .17); }
.dim, .dim-label { color: @dim; opacity: 1; }
.error { color: @red; }

infobar, infobar > revealer > box { background-color: @raised; background-image: none; color: @text;
  border: none; border-bottom: 1px solid @line; }
infobar.warning label { color: @accent; }
list { background-color: @bg; color: @text; }
list row { background-color: @bg; color: @text; border-bottom: 1px solid alpha(@line, .5); }
list row:hover { background-color: alpha(@main, .09); }
list row:selected { background-color: alpha(@accent, .18); }
list row:selected label { color: @accent; }
textview, textview text { background-color: @raised; color: @text; }
check, radio { background-image: none; background-color: @raised; color: @bg; border: 1px solid @dim;
  border-radius: 0; box-shadow: none; }
check:checked { background-color: @main; border-color: @main; }
radio { border-radius: 50%; }
radio:checked { background-color: @main; border-color: @main; box-shadow: inset 0 0 0 3px @raised; }
menu, .menu, .context-menu, popover { background-color: @raised; color: @text; border: 1px solid @line;
  border-radius: 0; }
menuitem:hover { background-color: alpha(@accent, .22); color: @accent; }
tooltip, tooltip.background { background-color: @raised; color: @text; border: 1px solid @dim; border-radius: 0; }
"""


def colors():
    return THEMES[current][1]


def css():
    defines = "".join(f"@define-color ws_{name} {value};\n" for name, value in colors().items())
    text = CSS
    for name in colors():
        # Own prefix, so that the desktop theme's colors are left alone
        text = text.replace(f"@{name}", f"@ws_{name}")
    return (defines + text).encode()
