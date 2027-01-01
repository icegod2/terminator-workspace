"""The look of the dashboard: an old terminal, light on black."""
from .i18n import noop


def _colors(bg, raised, line, text, main, dim, accent, info, red):
    return dict(bg=bg, raised=raised, line=line, text=text, main=main, dim=dim,
                accent=accent, info=info, red=red)


# main: what can be pressed or is running; accent: names, edits and busy ones
THEMES = {
    "green": (noop("磷光綠"), _colors("#050805", "#0a120b", "#1f4f2a", "#c9f7d3", "#4dff7c",
                                   "#55a86b", "#ffb000", "#4de8ff", "#ff6b5a")),
    "amber": (noop("琥珀"), _colors("#0a0600", "#150e03", "#5c3f0a", "#ffe3ad", "#ffb000",
                                  "#b5822a", "#ff8a4c", "#ffe08a", "#ff5c7a")),
    "blue": (noop("冰藍"), _colors("#04080d", "#08121b", "#1c4a68", "#cfeaff", "#5cc8ff",
                                 "#5b96bb", "#ffd166", "#7dffcf", "#ff6b6b")),
    "purple": (noop("霓虹紫"), _colors("#0b0713", "#150d22", "#4a2c70", "#ecdfff", "#c792ff",
                                    "#9878c0", "#ff6ac1", "#5ce1e6", "#ff7043")),
    "mono": (noop("黑白"), _colors("#080808", "#131313", "#444444", "#dddddd", "#c8c8c8",
                                 "#8f8f8f", "#ffffff", "#b0b0b0", "#ff6b5a")),
}
current = "green"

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
.tile.claude .number, .tile.busy .number { color: @accent; }
.caption { color: @dim; }

.column { font-weight: bold; color: @accent; }
.heading { font-weight: bold; color: @accent; }
/* GTK starts it 24 pixels wide, so the sides must stay below that */
.drag-icon { padding: 4px 10px; border: 1px solid @accent; background-color: @raised; }
.drop-zone:drop(active) { box-shadow: inset 0 0 0 2px @accent; }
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
.pane.tmux { border-left: 3px solid @main; }
.pane.command { border-left: 3px solid @info; }
.pane.shell { border-left: 3px solid @dim; }
.pane:hover { background-color: alpha(@main, .09); }
.pane.fixed:hover { background-color: @raised; border-color: @line; }
.pane.fixed.claude:hover { border-left-color: @accent; }
.pane.fixed.tmux:hover { border-left-color: @main; }
.pane.fixed.command:hover { border-left-color: @info; }
.pane.fixed.shell:hover { border-left-color: @dim; }
.pane.selected { border-color: @accent; background-color: alpha(@accent, .14); }
.icon.claude { color: @accent; } .icon.tmux { color: @main; }
.icon.command { color: @info; } .icon.shell { color: @dim; }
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
