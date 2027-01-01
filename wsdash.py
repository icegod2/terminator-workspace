#!/usr/bin/env python3
"""Workspace Dashboard: see, edit, save and restore Terminator workspaces."""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))


def main():
    parser = argparse.ArgumentParser(prog="wsdash", description="Terminator 工作區儀表板")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("gui", help="開啟 dashboard（預設）")
    s = sub.add_parser("save", help="儲存目前所有 Terminator 視窗")
    s.add_argument("--partial", action="store_true", help="即使有視窗讀不到也儲存")
    a = sub.add_parser("autosave", help="有變動才儲存；由排程定期執行")
    a.add_argument("--resume", action="store_true", help="略過還原，恢復被暫停的自動儲存")
    sub.add_parser("list", help="列出上次儲存的內容")
    r = sub.add_parser("restore", help="開啟儲存的視窗（不會關閉現有視窗）")
    r.add_argument("windows", nargs="*", type=int, metavar="N", help="視窗編號，省略表示全部")
    r.add_argument("--dry-run", action="store_true", help="只顯示會做什麼")
    args = parser.parse_args()

    if args.cmd in (None, "gui"):
        from wsdash.ui import run
        return run()

    from wsdash import autosave
    from wsdash.store import Conflict, Invalid, Store, outline
    store = Store()
    if args.cmd == "autosave":
        if args.resume:
            autosave.release(store)
        print(autosave.run_and_record(store)[1])
        return 0
    if args.cmd == "save":
        from wsdash.capture import save
        try:
            ok, problems, warnings = save(store, args.partial)
        except (Conflict, Invalid, OSError) as e:
            print(f"沒有儲存：{e}", file=sys.stderr)
            return 1
        for text in problems + warnings:
            print(f"注意：{text}", file=sys.stderr)
        print(f"已儲存到 {store.path}" if ok else "沒有儲存。", file=sys.stdout if ok else sys.stderr)
        if not ok and problems and not args.partial:
            print("確定要略過讀不到的視窗，可加上 --partial", file=sys.stderr)
        return 0 if ok else 1

    try:
        state, _ = store.load()
    except Invalid as e:
        print(f"錯誤：{e}", file=sys.stderr)
        return 1
    if not state:
        print("還沒有存檔，請先執行 wsdash save", file=sys.stderr)
        return 1
    if args.cmd == "list":
        print(f"儲存時間 {state.get('saved_at', '?')}")
        print("\n".join(outline(state)))
        meta = autosave.read(store)
        if meta.get("last_run"):
            import time
            when = time.strftime("%m/%d %H:%M", time.localtime(meta["last_run"]))
            print(f"自動儲存 {when}：{meta.get('last_result')}")
        return 0

    from wsdash import procs, restore
    from wsdash.providers import Context
    bad = [n for n in args.windows if not 1 <= n <= len(state["windows"])]
    if bad:
        print(f"錯誤：沒有視窗 {bad[0]}（共 {len(state['windows'])} 個）", file=sys.stderr)
        return 2
    planned = restore.plan(state, Context(procs.read_all()),
                           {n - 1 for n in args.windows} or None)
    for w in planned:
        print(f"視窗「{w['label']}」")
        for t in w["tabs"]:
            print(f"  {t['label']}")
            for step in t["terminals"]:
                print(f"    {step['cwd']}：" + restore.action(step).replace("\n", "\n      "))
                for note in step["notes"]:
                    print(f"      注意：{note}")
    if not args.dry_run:
        try:
            restore.launch(planned)
            autosave.release(store, settle=True)
        except (RuntimeError, OSError) as e:
            print(f"錯誤：{e}", file=sys.stderr)
            return 1
        print("已開啟。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
