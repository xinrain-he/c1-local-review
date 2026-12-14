#!/usr/bin/env python3
"""Entry point for the packaged app.

    C1LocalReview.exe            -> GUI control panel
    C1LocalReview.exe --serve …  -> run the review server only (headless)

Keeping both in one executable means the GUI can restart itself as the server
process, and the same binary can be used on a capture machine without a window.
"""
import sys
import os

# A windowed (no-console) build has sys.stdout/stderr set to None. Printing
# would then raise. Point them at the null device so logging code is safe.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

if "--serve" in sys.argv:
    sys.argv.remove("--serve")
    import server

    server.main()
else:
    import gui

    gui.main()
