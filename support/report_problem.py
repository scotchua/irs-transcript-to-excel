#!/usr/bin/env python3
"""
Report a problem. Runs only when someone double-clicks "report_a_problem".

Opens the folder that holds the exception reports, and the problem form in the web browser.
It sends nothing itself: the user decides what to type or attach, and presses Submit.
"""
from __future__ import annotations

import os
import subprocess
import sys
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "support")]

from resources import report_folder  # noqa: E402
from update import REPO  # noqa: E402

FORM = f"https://github.com/{REPO}/issues/new?template=problem.yml"


def main() -> int:
    print("Opening the problem form in your web browser. It needs a free GitHub account.")
    print("What you post there is PUBLIC.")
    print()
    print("  Never post a transcript, a workbook, a screenshot, or anything about a client.")
    folder = report_folder()
    if folder and folder.is_dir():
        print("  If the tool made an exception report, drag it from the folder that just opened")
        print("  into the form. It is built to leave out client data, but look it over first.")
        try:
            if os.name == "nt":
                os.startfile(folder)
            else:
                subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", str(folder)], check=False)
        except OSError:
            print(f"  The folder is: {folder}")
    if not webbrowser.open(FORM):
        print(f"\nThe browser did not open. Go to: {FORM}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
