"""Locate bundled data files whether running from source or from a frozen binary.

PyInstaller unpacks bundled data to a temporary directory and records it in
sys._MEIPASS. Paths built from __file__ point into that temp directory's
internal layout instead, so every read of reference/*.yaml has to go through
here or the frozen build fails at runtime with FileNotFoundError.
"""

from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS")


def resource_path(*parts: str) -> Path:
    """Path to a bundled read-only data file, e.g. resource_path("reference", "field_map.yaml")."""
    if is_frozen():
        return Path(sys._MEIPASS).joinpath(*parts)
    return Path(__file__).resolve().parent.parent.joinpath(*parts)


def app_version() -> str:
    """Read the VERSION file. Stamped into every workbook's Source Log.

    On a shared install this is the only way to tell which build produced a
    given workbook when someone questions a number weeks later.
    """
    try:
        return resource_path("VERSION").read_text(encoding="utf-8").strip() or "unknown"
    except OSError:
        return "unknown"


REPORT_FOLDER_FILE = resource_path("reference", "report-folder.txt")


def report_folder() -> Path | str | None:
    """The folder that gets every exception report. None when there is no setting, "" when there
    is one but it names no folder, so that the run can say so. A plain name such as Exceptions
    means a folder inside the tool's own folder, so it still works after the tool is moved.
    It has its own file, which is never in a package, so an update does not erase it."""
    try:
        data = REPORT_FOLDER_FILE.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        return ""
    # Some Windows programs save text as UTF-16, which starts with one of these marks.
    text = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig", errors="replace")
    for line in text.splitlines():
        line = line.strip().strip("\"'").strip()
        if line and not line.startswith("#"):
            return install_root() / line
    return ""


def set_report_folder(folder: str) -> None:
    REPORT_FOLDER_FILE.write_text("# Exception reports are saved in this folder. Delete this file to be asked "
                                  f"again.\n{folder}\n", encoding="utf-8")


def update_interrupted() -> bool:
    """True when an update stopped partway, so old and new files may be mixed."""
    return (install_root() / ".updating").exists()


INTERRUPTED = ("An update did not finish, so this copy may be incomplete. Double-click check_for_updates to fix it, "
               "then try again.")


def print_anything() -> None:
    """Show a "?" for a character this screen or log cannot show, so that an unusual client or
    file name never stops a run. Windows needs this when output goes to a file or a task log."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")


def install_root() -> Path:
    """Folder the tool is running from. Distinguishes the shared server copy
    from a copy someone pasted onto their own desktop."""
    if is_frozen():
        return Path(sys.executable).parent
    return Path(__file__).resolve().parent.parent


_SETTINGS_DEFAULTS = {
    "maintainer": "whoever maintains this tool",
    "accent_color": "1F3A5F",
    "accent_light": "E8EEF4",
    "ultratax_import_sheets": True,
    "reconciliation_tolerance": 10.00,
}


def settings() -> dict:
    """Firm settings from reference/settings.yaml, with safe defaults for anything missing."""
    out = dict(_SETTINGS_DEFAULTS)
    try:
        import yaml
        data = yaml.safe_load(resource_path("reference", "settings.yaml").read_text(encoding="utf-8")) or {}
        out.update({k: v for k, v in data.items() if v is not None})
    except Exception:
        pass
    return out
