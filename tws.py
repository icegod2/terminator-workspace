#!/usr/bin/env python3
"""Terminator Workspace: switch between, save and restore Terminator workspaces."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from tws import __version__, settings  # noqa: E402
from tws.i18n import tr  # noqa: E402


def main():
    settings.load()
    parser = argparse.ArgumentParser(prog="tws", description=tr("Terminator 工作區儀表板"))
    parser.add_argument("--version", action="version", version=f"tws {__version__}")
    sub = parser.add_subparsers(dest="cmd")
    g = sub.add_parser("gui", help=tr("直接開啟 dashboard；省略則只顯示頂端列圖示"))
    g.add_argument("--hidden", action="store_true", help=tr("登入桌面時使用：只顯示頂端列圖示，並等它準備好"))
    s = sub.add_parser("save", help=tr("儲存目前所有 Terminator 視窗"))
    s.add_argument("--name", help=tr("存成新的一份並命名；省略則取代目前選取的手動存檔"))
    s.add_argument("--partial", action="store_true", help=tr("即使有視窗讀不到也儲存"))
    sub.add_parser("autosave", help=tr("背景自動儲存，由排程定期執行；不會動到手動存檔"))
    a = sub.add_parser("list", help=tr("列出手動存檔的內容"))
    a.add_argument("--name", help=tr("指定哪一份手動存檔；省略則為目前選取的"))
    a.add_argument("--auto", action="store_true", help=tr("改列出自動儲存（重開機後為重開機前的那份）"))
    r = sub.add_parser("restore", help=tr("開啟儲存的視窗（不會關閉現有視窗）"))
    r.add_argument("windows", nargs="*", type=int, metavar="N", help=tr("視窗編號，省略表示全部"))
    r.add_argument("--name", help=tr("指定哪一份手動存檔；省略則為目前選取的"))
    r.add_argument("--dry-run", action="store_true", help=tr("只顯示會做什麼"))
    r.add_argument("--auto", action="store_true", help=tr("改用自動儲存（重開機後為重開機前的那份）"))
    args = parser.parse_args()

    if args.cmd in (None, "gui"):
        from tws import session
        if not os.environ.pop(session.IN_BACKGROUND, None) and (sys.stdin.isatty() or sys.stdout.isatty()):
            ended = session.detach([sys.executable, os.path.realpath(__file__), *sys.argv[1:]])
            if ended:  # it failed, or one that is running already has opened its window
                print(ended[1], end="", file=sys.stderr)
                return ended[0]
            print(tr("tws 已在背景執行；點選頂端列的圖示可開啟 dashboard，再執行一次 tws 也可以。"))
            return 0
        os.environ.update(session.through_x11(os.environ))  # GTK connects when it is imported
        from tws.ui import run
        # How long to wait for the top bar before the window is opened after all;
        # while the desktop starts it may take a moment
        return run(2000 if args.cmd is None else 10000 if args.hidden else 0)

    from tws import autosave
    from tws.store import Conflict, Invalid, Store, outline
    store = Store()
    if args.cmd == "autosave":
        print(tr(autosave.run_and_record(store)[1]))
        return 0
    if args.cmd == "save":
        from tws.capture import save
        try:
            ok, problems, warnings = save(store, args.partial, args.name)
        except (Conflict, Invalid, OSError) as e:
            print(tr("沒有儲存：{}", e), file=sys.stderr)
            return 1
        for text in problems + warnings:
            print(tr("注意：{}", text), file=sys.stderr)
        print(tr("已儲存為「{}」：{}", store.title(), store.path) if ok else tr("沒有儲存。"),
              file=sys.stdout if ok else sys.stderr)
        if not ok and problems and not args.partial:
            print(tr("確定要略過讀不到的視窗，可加上 --partial"), file=sys.stderr)
        return 0 if ok else 1

    try:
        if args.auto:
            state = autosave.before_reboot(store) or store.load(auto=True)[0]
        else:
            key = store.find(args.name) if args.name else store.active
            if not key:
                raise Invalid(tr("沒有叫「{}」的手動存檔", args.name))
            state, _ = store.load(key=key)
            if autosave.offer(store):
                print(tr("提示：有重開機前的自動儲存，可用 tws restore --auto 還原\n"), file=sys.stderr)
    except Invalid as e:
        print(tr("錯誤：{}", e), file=sys.stderr)
        return 1
    if not state:
        print(tr("還沒有自動儲存") if args.auto else tr("還沒有存檔，請先執行 tws save"), file=sys.stderr)
        return 1
    if args.cmd == "list":
        if not args.auto:
            print(tr("手動存檔：") + tr("、").join(("*" if s["key"] == key else "") + s["title"]
                                       for s in store.saves()))
        print(tr("儲存時間 {}", state.get("saved_at", "?")))
        print("\n".join(outline(state)))
        meta = autosave.read(store)
        if meta.get("last_run"):
            import time
            when = time.strftime("%m/%d %H:%M", time.localtime(meta["last_run"]))
            print(tr("自動儲存 {}：{}", when, tr(str(meta.get("last_result")))))
        return 0

    from tws import procs, restore
    from tws.providers import Context
    bad = [n for n in args.windows if not 1 <= n <= len(state["windows"])]
    if bad:
        print(tr("錯誤：沒有視窗 {}（共 {} 個）", bad[0], len(state["windows"])), file=sys.stderr)
        return 2
    planned = restore.plan(state, Context(procs.read_all()),
                           {n - 1 for n in args.windows} or None)
    for w in planned:
        print(tr("視窗「{}」", w["label"]))
        for t in w["tabs"]:
            print(f"  {t['label']}")
            for step in t["terminals"]:
                print(tr("    {}：", step["cwd"]) + restore.action(step).replace("\n", "\n      "))
                for note in step["notes"]:
                    print(tr("      注意：{}", note))
    if not args.dry_run:
        try:
            restore.launch(planned)
            autosave.restored(store)
        except (RuntimeError, OSError) as e:
            print(tr("錯誤：{}", e), file=sys.stderr)
            return 1
        print(tr("已開啟。"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
