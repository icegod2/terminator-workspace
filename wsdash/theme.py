"""The look of the dashboard: an old terminal, green and amber on black."""

COLORS = {
    "bg": "#050805", "raised": "#0a120b", "line": "#1f4f2a", "text": "#c9f7d3",
    "green": "#4dff7c", "dim": "#55a86b", "amber": "#ffb000", "cyan": "#4de8ff", "red": "#ff6b5a",
}

CSS = """
window, dialog, messagedialog, .background, paned, scrolledwindow, viewport {
  background-color: @bg; background-image: none; color: @text; }
window *, dialog *, messagedialog *, tooltip * { font-family: "DejaVu Sans Mono", "Noto Sans Mono CJK TC", monospace; font-size: 13px; }
decoration { border-radius: 0; }

headerbar, .titlebar { background: @bg; color: @green; border: none; border-radius: 0;
  border-bottom: 1px solid @line; box-shadow: none; }
headerbar .title { color: @green; font-weight: bold; }
headerbar .subtitle { color: @dim; font-size: 11px; }

button { background-image: none; background-color: @bg; color: @green; border: 1px solid @line;
  border-radius: 0; box-shadow: none; text-shadow: none; -gtk-icon-shadow: none; padding: 4px 12px; }
button:hover { background-color: alpha(@green, .14); border-color: @green; }
button:active, button:checked { background-color: alpha(@green, .26); }
button:focus { border-color: @amber; }
button:disabled, button:disabled label { color: alpha(@dim, .55); border-color: alpha(@line, .7); }
button.suggested-action:not(:disabled) { background-color: @amber; border-color: @amber; }
button.suggested-action:not(:disabled) label { color: @bg; font-weight: bold; }
button.flat, headerbar button.titlebutton { border-color: transparent; }

entry { background-image: none; background-color: @raised; color: @text; caret-color: @amber;
  border: 1px solid @line; border-radius: 0; box-shadow: none; min-height: 26px; }
entry:focus { border-color: @amber; }
entry image { color: @dim; }
entry selection, label selection, textview text selection { background-color: @amber; color: @bg; }

paned > separator { background-image: none; background-color: @line; background-clip: content-box;
  min-width: 1px; min-height: 1px; }
scrollbar, scrollbar trough { background-color: transparent; border: none; }
scrollbar slider { background-color: @line; border-radius: 0; }
scrollbar slider:hover { background-color: @dim; }

.tools { padding: 8px 12px; border-bottom: 1px solid @line; }
.stats { padding: 8px 12px; border-bottom: 1px solid @line; }
.tile { padding: 2px 10px; border: 1px solid @line; }
.tile .number { font-weight: bold; color: @green; }
.tile.zero .number, .tile.zero .caption { color: @dim; }
.tile.claude .number, .tile.busy .number { color: @amber; }
.caption { color: @dim; }

.column { font-weight: bold; color: @amber; }
.heading { font-weight: bold; color: @amber; }
/* GTK starts it 24 pixels wide, so the sides must stay below that */
.drag-icon { padding: 4px 10px; border: 1px solid @amber; background-color: @raised; }
.drop-zone:drop(active) { box-shadow: inset 0 0 0 2px @amber; }
.card { border: 1px solid @line; }
.card.drop-target { border-color: @amber; background-color: alpha(@amber, .14); }
.card.current { border-color: @amber; }
.work-tab { color: @green; margin-top: 4px; }
.card-head { padding: 2px 4px; min-height: 34px; }
.fold { padding: 4px 8px; }
.arrow { color: @green; font-size: 17px; }
notebook, notebook > stack, notebook > header { background: transparent; border: none; box-shadow: none; }
notebook > header { border-bottom: 1px solid @line; padding: 0 6px; }
notebook > header tab { background: transparent; color: @dim; padding: 3px 12px; min-height: 22px;
  border: none; border-bottom: 2px solid transparent; box-shadow: none; }
notebook > header tab:hover { color: @green; }
notebook > header tab:checked { color: @green; border-bottom-color: @amber; }

.close-tab { padding: 0 2px; margin-left: 6px; min-height: 18px; min-width: 18px; color: @dim; }
.close-tab:hover { color: @red; border-color: @red; }

.pane { background-color: @raised; padding: 6px 12px; border: 1px solid @line; }
.pane.claude { border-left: 3px solid @amber; }
.pane.tmux { border-left: 3px solid @green; }
.pane.command { border-left: 3px solid @cyan; }
.pane.shell { border-left: 3px solid @dim; }
.pane:hover { background-color: alpha(@green, .09); }
.pane.fixed:hover { background-color: @raised; border-color: @line; }
.pane.fixed.claude:hover { border-left-color: @amber; }
.pane.fixed.tmux:hover { border-left-color: @green; }
.pane.fixed.command:hover { border-left-color: @cyan; }
.pane.fixed.shell:hover { border-left-color: @dim; }
.pane.selected { border-color: @amber; background-color: alpha(@amber, .14); }
.icon.claude { color: @amber; } .icon.tmux { color: @green; }
.icon.command { color: @cyan; } .icon.shell { color: @dim; }
.path { color: @dim; font-size: 12px; }

.chip { font-size: 11px; font-weight: bold; padding: 1px 7px; }
.chip.ok { color: @green; background-color: alpha(@green, .15); }
.chip.busy { color: @bg; background-color: @amber; }
.chip.off { color: @dim; background-color: alpha(@dim, .16); }
.chip.bad { color: @red; background-color: alpha(@red, .17); }
.dim, .dim-label { color: @dim; opacity: 1; }
.error { color: @red; }

infobar, infobar > revealer > box { background-color: @raised; background-image: none; color: @text;
  border: none; border-bottom: 1px solid @line; }
infobar.warning label { color: @amber; }
list { background-color: @bg; color: @text; }
list row { background-color: @bg; color: @text; border-bottom: 1px solid alpha(@line, .5); }
list row:hover { background-color: alpha(@green, .09); }
list row:selected { background-color: alpha(@amber, .18); }
list row:selected label { color: @amber; }
textview, textview text { background-color: @raised; color: @text; }
check, radio { background-image: none; background-color: @raised; color: @bg; border: 1px solid @dim;
  border-radius: 0; box-shadow: none; }
check:checked { background-color: @green; border-color: @green; }
radio { border-radius: 50%; }
radio:checked { background-color: @green; border-color: @green; box-shadow: inset 0 0 0 3px @raised; }
menu, .menu, .context-menu, popover { background-color: @raised; color: @text; border: 1px solid @line;
  border-radius: 0; }
menuitem:hover { background-color: alpha(@amber, .22); color: @amber; }
tooltip, tooltip.background { background-color: @raised; color: @text; border: 1px solid @dim; border-radius: 0; }
"""


def css():
    defines = "".join(f"@define-color ws_{name} {value};\n" for name, value in COLORS.items())
    text = CSS
    for name in COLORS:
        # Own prefix, so that the desktop theme's colors are left alone
        text = text.replace(f"@{name}", f"@ws_{name}")
    return (defines + text).encode()
