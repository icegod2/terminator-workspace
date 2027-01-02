"""Open saved windows again in a new Terminator, leaving existing ones alone."""
import copy
import os
import shlex
import shutil
import subprocess
import time

from configobj import ConfigObj

from . import procs as P, session
from .capture import PROFILE_PREFIX
from .i18n import tr
from .providers import BY_KEY, CONVERSATIONS
from .providers.command import LOCAL, shell
from .store import describe, private_dir, state_dir, tab_label, terminals, window_label, write_private

LAYOUT = "terminator-workspace"
PLUGIN = "TerminatorWorkspace"


def config_dir():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                        "terminator")


def run_line(cwd, line):
    """Shell line that runs a program the way the user would at the prompt."""
    # In the very shell that stays afterwards. `bash -ic line` would become the
    # program, which leaves the terminal to a process group that is gone once
    # it ends, and the next shell then cannot read from it.
    return f"cd -- {shlex.quote(cwd)} && {shell(LOCAL + line)}"


def plan(state, ctx, selected=None):
    """Decide what every terminal will do, without doing anything.

    Returns [{"window", "label", "tabs": [{"tab", "label", "terminals"}]}].
    Each terminal is a step: label, cwd, notes, tmux (name or None), attach,
    run (shell line or None), show (the command as the user knows it) and
    windows (the tmux windows to rebuild, whose panes have cwd, run, show).
    """
    live_tmux = {s["name"] for s in ((ctx.data["tmux"] or {}).get("sessions") or {}).values()}
    planned_tmux, planned = {}, set()

    def program(programs, notes):
        """(run, show) for the program of one terminal or tmux pane."""
        for key in CONVERSATIONS + ("command",):
            if key not in programs:
                continue
            data = programs[key]
            line, note = BY_KEY[key].launch(data, ctx)
            if line and key in CONVERSATIONS:
                if (key, data["session_id"]) in planned:
                    line, note = None, tr("同一個 {} 對話已在前面的窗格開啟，只開啟 shell", BY_KEY[key].label)
                elif not os.path.isdir(data["cwd"]):
                    line, note = None, tr("{} 對話目錄不存在，只開啟 shell", BY_KEY[key].label)
                planned.add((key, data["session_id"]))
            if note:
                notes.append(note)
            if not line:
                return None, None
            if key == "command":  # brings its own shell
                return line, BY_KEY[key].show(data)
            return run_line(data["cwd"], line), line
        return None, None

    def tmux_windows(term, step):
        shown = {"active": True, "cwd": term["cwd"], "run": step["run"], "show": step["show"]}
        windows = []
        for w in term["programs"]["tmux"].get("windows") or []:
            panes = []
            for n, p in enumerate(w["panes"]):
                if p.get("shown"):
                    panes.append(shown)
                    continue
                notes = []
                run, show = program(p["programs"], notes)
                if not os.path.isdir(p["cwd"]):
                    notes.append(tr("目錄不存在，改用家目錄"))
                step["notes"] += [tr("tmux 窗格 {}.{}：{}", w["index"], n, x) for x in notes]
                panes.append({"active": p["active"], "cwd": p["cwd"], "run": run, "show": show})
            windows.append(dict(w, panes=panes))
        return windows or [{"index": None, "name": "", "active": True, "layout": None,
                            "panes": [shown]}]

    result = []
    for n, w in enumerate(state["windows"]):
        if selected is not None and n not in selected:
            continue
        tabs = []
        for i, t in enumerate(w["tabs"]):
            steps = []
            for _, term in terminals(t["layout"]):
                step = {"label": describe(term, ctx), "cwd": term["cwd"], "notes": [],
                        "tmux": (term["programs"].get("tmux") or {}).get("session"),
                        "attach": False, "run": None, "show": None, "windows": []}
                steps.append(step)
                if not os.path.isdir(term["cwd"]):
                    step["notes"].append(tr("目錄不存在，改用家目錄"))
                if step["tmux"]:
                    if "tmux" in ctx.errors:
                        step["notes"].append(tr("無法查詢 tmux，只會接回或建立 session，不執行程式"))
                        step["attach"] = True
                    elif step["tmux"] in live_tmux:
                        step["attach"] = True
                    elif step["tmux"] in planned_tmux:  # two terminals on one session
                        step["windows"] = planned_tmux[step["tmux"]]
                        continue
                    if step["attach"]:
                        step["windows"] = tmux_windows({"programs": {"tmux": {}},
                                                        "cwd": term["cwd"]}, step)
                        continue
                step["run"], step["show"] = program(term["programs"], step["notes"])
                if step["tmux"]:
                    step["windows"] = planned_tmux[step["tmux"]] = tmux_windows(term, step)
            tabs.append({"tab": t, "label": tab_label(t, i), "terminals": steps})
        result.append({"window": w, "label": window_label(w), "tabs": tabs})
    return result


def action(step):
    """What a step will do, in words; several lines for a larger tmux session."""
    def runs(show, indent="  "):
        return tr("執行 ") + show.replace("\n", "\n" + indent)

    if not step["tmux"]:
        return runs(step["show"]) if step["show"] else tr("開啟 shell")
    if step["attach"]:
        return tr("接回 tmux「{}」", step["tmux"])
    panes = [(w, n, p) for w in step["windows"] for n, p in enumerate(w["panes"])]
    text = tr("重建 tmux「{}」", step["tmux"])
    if len(panes) == 1:
        show = panes[0][2]["show"]
        return text + (tr("並{}", runs(show)) if show else "")
    lines = [tr("{}：{} 個 window、{} 個窗格", text, len(step["windows"]), len(panes))]
    for w, n, p in panes:
        lines.append(tr("  {}.{} {}：", w["index"], n, p["cwd"]) + (runs(p["show"], "      ") if p["show"] else "shell"))
    return "\n".join(lines)


def literal(text):
    """Quote for the shell and for tmux, which would expand #{...}."""
    return shlex.quote(text.replace("#", "##"))


def build_session(step, prefix):
    """{path: text}: a script that creates a whole tmux session, detached."""
    files, active = {}, None
    session = shlex.quote("=" + step["tmux"])
    out = ["#!/bin/bash",
           f"tmux has-session -t {session} 2>/dev/null && exit 0",
           "read -r lines cols < <(stty size 2>/dev/null)"]
    for i, w in enumerate(step["windows"]):
        name = f" -n {literal(w['name'])}" if w["name"] else ""
        for n, p in enumerate(w["panes"]):
            start = f" -c {literal(p['cwd'] if os.path.isdir(p['cwd']) else os.path.expanduser('~'))}"
            if p["run"]:
                script = f"{prefix}-tmux-{i}-{n}.sh"
                files[script] = (f"#!/bin/bash\ncd -- {shlex.quote(p['cwd'])} 2>/dev/null || cd\n"
                                 f"{p['run']}\nexec bash\n")
                start += " " + shlex.quote("exec bash " + shlex.quote(script))
            if i == n == 0:
                out.append("read -r session window pane < <(tmux new-session -d -P "
                           "-F '#{session_id} #{window_id} #{pane_id}' "
                           f"-s {literal(step['tmux'])} -x \"${{cols:-80}}\" -y \"${{lines:-24}}\"{name}{start})")
                out.append('[ -n "$session" ] || exit 1')
                if w["index"] is not None:
                    # Fails harmlessly if it has that number already
                    out.append(f'tmux move-window -s "$window" -t "$session:{w["index"]}" 2>/dev/null')
            elif n == 0:
                out.append("read -r window pane < <(tmux new-window -d -P "
                           f"-F '#{{window_id}} #{{pane_id}}' -t \"$session:{w['index']}\"{name}{start})")
            else:
                out.append(f'pane=$(tmux split-window -d -P -F "#{{pane_id}}" -t "$pane"{start})')
                # Even out the sizes, or there is soon no room for another one
                out.append('tmux select-layout -t "$window" tiled >/dev/null')
            if p["active"]:
                out.append('chosen=$pane')
        if len(w["panes"]) > 1:
            out.append(f'tmux select-layout -t "$window" {shlex.quote(w["layout"])} >/dev/null')
            out.append('tmux select-pane -t "$chosen"')
        if w["active"]:
            out.append('active=$window')
    out.append('tmux select-window -t "$active"')
    files[f"{prefix}-tmux.sh"] = "\n".join(out) + "\n"
    return files


def scripts(step, path):
    """{path: text} of the files that start one terminal."""
    head = f"#!/bin/bash\ncd -- {shlex.quote(step['cwd'])} 2>/dev/null || cd\n"
    if not step["tmux"]:
        return {path: head + (step["run"] + "\n" if step["run"] else "") + "exec bash\n"}
    files = build_session(step, path[:-3])
    # Terminals sharing a session start together: one builds, the others wait.
    # -o keeps the tmux server from inheriting, and so holding, the lock.
    lock = os.path.join(os.path.dirname(path), "tmux.lock")
    files[path] = (f"{head}flock -o {shlex.quote(lock)} bash {shlex.quote(path[:-3] + '-tmux.sh')}\n"
                   f"tmux attach-session -t {shlex.quote('=' + step['tmux'])}\nexec bash\n")
    return files


def plain(text):
    """Names must survive ConfigObj: no interpolation, one kind of quote."""
    text = "".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in text or "")
    if '"' in text and "'" in text:
        text = text.replace('"', "'")
    return text.replace("%(", "% (")


def build_config(planned, folder, user_config=None):
    """(ConfigObj, {path: script text}) for the planned windows."""
    path = user_config or os.path.join(config_dir(), "config")
    source = path if os.path.exists(path) else None
    config = ConfigObj(source, encoding="utf-8", interpolation=False)
    for section in ("global_config", "keybindings", "profiles", "layouts", "plugins"):
        config.setdefault(section, {})
    enabled = config["global_config"].get("enabled_plugins")
    if enabled is None:  # Terminator's own default, which our entry would replace
        enabled = ["LaunchpadBugURLHandler", "LaunchpadCodeURLHandler", "APTURLHandler"]
    enabled = [enabled] if isinstance(enabled, str) else list(enabled)
    if PLUGIN not in enabled:
        config["global_config"]["enabled_plugins"] = [e for e in enabled if e] + [PLUGIN]

    layout, files, counter = {}, {}, 0

    def add(kind, parent, order, **values):
        nonlocal counter
        counter += 1
        name = f"child{counter}"
        layout[name] = dict({"type": kind, "parent": parent, "order": str(order)}, **values)
        return name

    def add_node(node, parent, order, steps):
        if node["type"] == "Terminal":
            script = os.path.join(folder, f"{counter + 1}.sh")
            files.update(scripts(next(steps), script))
            base = node.get("profile") or "default"
            if base not in config["profiles"]:
                base = "default"
            profile = f"{PROFILE_PREFIX}:{counter + 1}:{base}"
            settings = copy.deepcopy(dict(config["profiles"].get(base, {})))
            settings.update(use_custom_command="True",
                            custom_command=f"bash {shlex.quote(script)}")
            config["profiles"][profile] = settings
            extra = {"title": plain(node["title"])} if node.get("title") else {}
            add("Terminal", parent, order, profile=profile, **extra)
        else:
            name = add(node["type"], parent, order, ratio=str(node["ratio"]))
            for i, child in enumerate(node["children"]):
                add_node(child, name, i, steps)

    for item in planned:
        w = item["window"]
        values = {}
        if w.get("size"):
            values["size"] = [str(x) for x in w["size"]]
        if w.get("position"):
            values["position"] = "{}:{}".format(*w["position"])
        if w.get("maximised"):
            values["maximised"] = "True"
        if w.get("name"):
            values["title"] = plain(w["name"])
        window = add("Window", "", 0, **values)
        tabs = item["tabs"]
        if len(tabs) == 1:
            # Terminator cannot open a notebook with a single tab
            add_node(tabs[0]["tab"]["layout"], window, 0, iter(tabs[0]["terminals"]))
            continue
        # A one-item list would be read back as a plain string, but there are
        # always at least two tabs here.
        notebook = add("Notebook", window, 0, labels=[plain(t["tab"].get("name")) for t in tabs],
                       active_page=str(min(max(w.get("active_tab") or 0, 0), len(tabs) - 1)))
        for i, t in enumerate(tabs):
            add_node(t["tab"]["layout"], notebook, i, iter(t["terminals"]))
    config["layouts"][LAYOUT] = layout
    return config, files


def clean_env():
    """Terminals must not believe they run inside this process's terminal."""
    inside_claude = "CLAUDECODE" in os.environ
    return {k: v for k, v in os.environ.items()
            if k not in ("TMUX", "TMUX_PANE", "GIO_LAUNCHED_DESKTOP_FILE",
                         "GIO_LAUNCHED_DESKTOP_FILE_PID")
            and not k.startswith("TERMINATOR_")
            and not (inside_claude and (k.startswith("CLAUDE") and k != "CLAUDE_CONFIG_DIR"
                                        or k == "AI_AGENT"))}


def remove_old_runs(root):
    """Delete generated files whose Terminator is gone."""
    used = [" ".join(P.cmdline(p)) for p in P.read_all()]
    for name in os.listdir(root):
        path = os.path.join(root, name)
        if time.time() - os.stat(path).st_mtime > 60 and not any(path in c for c in used):
            shutil.rmtree(path, ignore_errors=True)


def launch(planned):
    """Open the planned windows. Returns the pid of the new Terminator."""
    if not planned:
        raise RuntimeError(tr("沒有選擇任何視窗"))
    program = shutil.which("terminator")
    if not program:
        raise RuntimeError(tr("找不到 terminator"))
    root = private_dir(os.path.join(state_dir(), "run"))
    remove_old_runs(root)
    folder = private_dir(os.path.join(root, f"{time.strftime('%Y%m%d-%H%M%S')}-{time.time_ns() % 10**6}"))
    config, files = build_config(planned, folder)
    for path, text in files.items():
        write_private(path, text)
    config_path = os.path.join(folder, "config")
    config.filename = None  # makes write() return the lines
    write_private(config_path, "\n".join(
        x.decode("utf-8") if isinstance(x, bytes) else x for x in config.write()) + "\n")
    with open(os.path.join(folder, "terminator.log"), "w") as log:
        proc = subprocess.Popen([program, "-u", "-g", config_path, "-l", LAYOUT],
                                stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                env=session.through_x11(clean_env()), cwd=os.path.expanduser("~"),
                                start_new_session=True)
    try:
        code = proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        return proc.pid
    with open(os.path.join(folder, "terminator.log")) as log:
        raise RuntimeError(tr("Terminator 啟動後隨即結束（代碼 {}）：{}", code, log.read()[-800:]))
