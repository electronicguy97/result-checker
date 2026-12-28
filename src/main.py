"""Entry point: opens the window, or with --check runs one silent check for Task Scheduler."""

import argparse
import os
import sys
import threading
from datetime import datetime

import engine
import toast
import windows
from store import Store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--data-dir")
    parser.add_argument("--task-name", default=windows.TASK_NAME)
    parser.add_argument("--shortcut-dir")  # for tests, instead of the Start menu
    parser.add_argument("--text-size", type=int, choices=range(100, 226), metavar="PERCENT")  # for tests, too
    args = parser.parse_args()
    data_dir = args.data_dir or os.path.join(os.environ["LOCALAPPDATA"], "ResultChecker")
    usual = not args.data_dir and args.task_name == windows.TASK_NAME

    if args.check:
        try:
            store = Store(data_dir)
            notify = toast.notifier_for(
                toast.shortcut_for(args.shortcut_dir, usual), sys.executable, windows.notify,
                lambda what, detail: store.log(datetime.now(), None, what, detail))
            engine.run_check(store, notify=notify, scheduled=True)
            store.close()
        except Exception:
            # An error window would hang here and block later runs. The list screen shows the stopped check.
            sys.exit(1)
        return

    # The first window needs this from Windows, and it can take half a second. Meanwhile the window's code loads.
    threading.Thread(target=windows.wake_graphics, daemon=True).start()
    import theme
    import ui
    if args.text_size:
        theme.windows_text_size = lambda: args.text_size
    task_args = [part for name, value in (("--data-dir", args.data_dir), ("--shortcut-dir", args.shortcut_dir)) if value
                 for part in (name, value)]
    ui.run(data_dir, args.task_name, task_args, toast.shortcut_for(args.shortcut_dir, usual))


if __name__ == "__main__":
    main()
