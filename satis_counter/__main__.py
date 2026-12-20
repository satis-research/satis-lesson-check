import sys

if sys.version_info < (3, 12):  # noqa: UP036 - the point of this file
    # Written for any Python 3, so that a cron line with an old `python3` fails quietly: one line in
    # the counter's log, exit 0 (the rest of the counter needs 3.12 or later).
    import os
    import time

    args = sys.argv[1:]
    said = "not run: Python %d.%d; the counter needs 3.12 or later" % sys.version_info[:2]  # noqa: UP031
    try:
        by_hand = sys.stderr.isatty()
    except (AttributeError, ValueError):
        by_hand = False
    if "--count-only" in args or by_hand:  # a person at a terminal: say it there as well (cron stays quiet)
        sys.stderr.write(
            "satis_counter: %s (run it as `/full/path/to/pythonX.Y -m satis_counter ...` "  # noqa: UP031
            "with a newer Python)\n" % said
        )
    folder = None
    for i, arg in enumerate(args):
        if arg == "--dir" and i + 1 < len(args):
            folder = args[i + 1]
        elif arg.startswith("--dir="):
            folder = arg[len("--dir=") :]
    if folder:
        try:
            folder = os.path.expanduser(folder)
            os.makedirs(folder, mode=0o700, exist_ok=True)  # a first run names a new folder
            with open(os.path.join(folder, "counts.log"), "a") as log:
                log.write(
                    "%s not run: Python %d.%d; the counter needs 3.12 or later "  # noqa: UP031
                    "(give its full path in the cron line)\n"
                    % (time.strftime("%Y-%m-%d %H:%M"), sys.version_info[0], sys.version_info[1])
                )
        except OSError:
            pass
    sys.exit(0)

from .nightly import main

sys.exit(main())
