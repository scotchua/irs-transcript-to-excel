"""
First run, updates, and the self-test. Nothing here goes online: the update tests use a made-up
release in place of GitHub.
"""
from __future__ import annotations

import contextlib
import errno
import hashlib
import io
import json
import os
import shutil
import sys
import types
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SUPPORT = next((p for p in (ROOT / "support", ROOT / "variants" / "outside" / "files" / "support") if p.is_dir()), None)


def run_all(check, tmp: Path) -> None:
    first_run_tests(check, tmp / "first run")
    if SUPPORT is None:
        print("  skip updates (not part of this copy)")
        return
    sys.path.insert(0, str(SUPPORT))
    update_tests(check, tmp / "updates")


def first_run_tests(check, tmp: Path) -> None:
    import resources
    import run_transcript as rt

    class NoWindows:                        # makes "import tkinter" fail, so the question is typed
        def find_spec(self, name, path=None, target=None):
            if name.split(".")[0] == "tkinter":
                raise ImportError(name)

    held = {k: sys.modules.pop(k) for k in list(sys.modules) if k.split(".")[0] == "tkinter"}
    before = resources.REPORT_FOLDER_FILE, resources.install_root
    block = NoWindows()
    sys.meta_path.insert(0, block)
    try:
        other = tmp / "My reports"
        blocked = tmp / "a file.txt"
        for n, (name, answer, want) in enumerate((
                ("Enter means the Exceptions folder", "", None), ("another folder is used", f"'{other}'", other),
                ("a folder that cannot be used falls back", str(blocked), None),
                ("a bare word falls back", "reports", None),
                # Windows turns ~name into C:\\Users\\name, which an administrator can create, so it is not an error there.
                ("a person who does not exist falls back", "x" if os.name == "nt" else "~nosuchuser/x", None),
                ("a broken path falls back", str(tmp / "a\0b"), None))):
            tool = tmp / f"Tool {n}"
            (tool / "reference").mkdir(parents=True)
            blocked.write_text("x", encoding="utf-8")
            resources.REPORT_FOLDER_FILE = tool / "reference" / "report-folder.txt"
            resources.install_root = lambda tool=tool: tool
            rt.input = lambda _="", a=answer: a
            with contextlib.redirect_stdout(io.StringIO()):
                rt._ask_report_folder()
            got = resources.report_folder()
            check(f"first run: {name}", got == (want or tool / "Exceptions") and got.is_dir(), f"{got}")
        tool = tmp / "Tool nobody"
        (tool / "reference").mkdir(parents=True)
        resources.REPORT_FOLDER_FILE = tool / "reference" / "report-folder.txt"
        resources.install_root = lambda: tool

        def nobody(_=""):
            raise RuntimeError("input(): lost sys.stdin")
        rt.input = nobody
        with contextlib.redirect_stdout(io.StringIO()):
            rt._ask_report_folder()
        check("first run: with nobody there to answer, it uses the usual folder", resources.report_folder() == tool / "Exceptions")
        # The same question in a window. A parent would hide it on a Mac.
        sys.meta_path.remove(block)
        for n, (name, yes, picked, want) in enumerate((("Yes", True, "", None), ("No and a folder", False, str(other), other),
                                                       ("No and then Cancel", False, "", None)), 10):
            tool = tmp / f"Tool {n}"
            (tool / "reference").mkdir(parents=True)
            resources.REPORT_FOLDER_FILE = tool / "reference" / "report-folder.txt"
            resources.install_root = lambda tool=tool: tool
            given = {}
            tk = types.ModuleType("tkinter")
            tk.Tk = lambda: types.SimpleNamespace(withdraw=lambda: None, destroy=lambda: None)
            tk.messagebox = types.SimpleNamespace(askyesno=lambda *a, yes=yes, **k: given.update(k) or yes)
            tk.filedialog = types.SimpleNamespace(askdirectory=lambda picked=picked, **k: given.update(k) or picked)
            sys.modules["tkinter"] = tk
            with contextlib.redirect_stdout(io.StringIO()):
                rt._ask_report_folder()
            got = resources.report_folder()
            check(f"first run window: {name}", got == (want or tool / "Exceptions") and "parent" not in given, f"{got} {given}")
        del sys.modules["tkinter"]
        sys.meta_path.insert(0, block)
        rt.input = lambda _="": check("first run: it asks only once", False)
        rt._ask_report_folder()
        check("first run: it asks only once", True)
        mark, argv, out = resources.install_root() / ".updating", sys.argv, io.StringIO()
        mark.write_text("{}", encoding="utf-8")
        sys.argv = ["run_transcript.py", "x.txt"]
        try:
            with contextlib.redirect_stdout(out):
                code = rt.main()
        finally:
            sys.argv = argv
            mark.unlink()
        check("a half-finished update stops a run and says what to do",
              code == 1 and "check_for_updates" in out.getvalue(), out.getvalue())
    finally:
        sys.meta_path.remove(block)
        sys.modules.update(held)
        rt.__dict__.pop("input", None)
        resources.REPORT_FOLDER_FILE, resources.install_root = before
    before = resources.REPORT_FOLDER_FILE
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out):
            code = rt._self_test()
    finally:
        resources.REPORT_FOLDER_FILE = before
    check("the self-test passes and saves no report", code == 0, out.getvalue())


def update_tests(check, tmp: Path) -> None:
    import update

    def tool(name: str) -> Path:
        root = tmp / name
        for rel, text in {"VERSION": "1.0.0\n", "scripts/run_transcript.py": "old", "reference/field_map.yaml": "old",
                          "reference/settings.yaml": "mine", "reference/report-folder.txt": "Exceptions",
                          "support/update.py": "old", "run_mac.command": "old", "Exceptions/a.txt": "keep"}.items():
            (root / rel).parent.mkdir(parents=True, exist_ok=True)
            (root / rel).write_text(text, encoding="utf-8")
        return root

    def release(version="1.10.0", files=None, digest=None, url=None, tag=None, top="TranscriptToExcel/"):
        """Stands in for GitHub: answers the version question, then hands over the zip."""
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            for rel, text in (files or {"VERSION": f"{version}\n", "scripts/run_transcript.py": "new",
                                        "scripts/extra.py": "new", "reference/field_map.yaml": "new",
                                        "reference/settings.yaml": "theirs", "support/update.py": "new",
                                        "run_mac.command": "new"}).items():
                z.writestr(top + rel, text)
        body = data.getvalue()
        name = f"TranscriptToExcel-{version}-Mac.zip"
        info = {"tag_name": tag or f"v{version}", "assets": [
            {"name": name, "browser_download_url": url or update.DOWNLOADS + f"v{version}/{name}",
             "digest": digest if digest is not None else "sha256:" + hashlib.sha256(body).hexdigest()}]}

        def get(where: str, dest: Path) -> None:
            dest.write_bytes(json.dumps(info).encode() if where == update.LATEST else body)
        return get

    def go(root: Path, get, answer="y", try_out=lambda root: True) -> tuple[int, str]:
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = update.main(root, get, lambda _: answer, try_out, "Mac")
        return code, out.getvalue()

    def read(root: Path) -> dict:
        return {p.relative_to(root).as_posix(): p.read_text(encoding="utf-8")
                for p in sorted(root.rglob("*")) if p.is_file() and update.BACKUP not in p.parts}

    root = tool("good")
    code, said = go(root, release())
    now = read(root)
    check("update: new files go in, and 1.10.0 counts as newer than 1.0.0",
          code == 0 and now["VERSION"] == "1.10.0\n" and now["scripts/run_transcript.py"] == now["scripts/extra.py"] == "new",
          said)
    check("update: settings and saved reports are kept",
          (now["reference/settings.yaml"], now["reference/report-folder.txt"], now["Exceptions/a.txt"])
          == ("mine", "Exceptions", "keep"), f"{now}")
    check("update: the old version is kept", (root / update.BACKUP / "scripts" / "run_transcript.py").read_text() == "old")
    check("update: the Mac file can still be double-clicked",
          sys.platform == "win32" or (root / "run_mac.command").stat().st_mode & 0o111 == 0o111)
    code, said = go(root, release())
    check("update: nothing to do when it is current", code == 0 and "newest version" in said, said)

    # A download program that says it worked but saved nothing.
    class Quiet:
        returncode = 0
    run, which = update.subprocess.run, update.shutil.which
    update.subprocess.run, update.shutil.which = lambda *a, **k: Quiet, lambda _: "curl"
    try:
        code, said = go(tool("nothing arrived"), update.fetch)
    except Exception as e:
        code, said = 0, repr(e)
    finally:
        update.subprocess.run, update.shutil.which = run, which
    check("update: a download that saved nothing is explained", code == 1 and "no update to give" in said, said)

    def offline(where, dest):
        raise update.Problem("Could not reach GitHub.")

    def breaks(root):
        raise KeyboardInterrupt

    def crashes(root):
        raise ValueError("odd")

    whole = {"VERSION": "1.10.0\n", "scripts/run_transcript.py": "n", "reference/field_map.yaml": "n", "support/update.py": "n"}
    outside = {"VERSION": "1.10.0\n", "scripts/run_transcript.py": "n", "reference/field_map.yaml": "n",
               "support/update.py": "n", "../../escaped.txt": "n"}
    for name, get, kw in (
            ("the answer is no", release(), {"answer": "n"}), ("the answer is just Enter", release(), {"answer": ""}),
            ("there is no internet", offline, {}),
            ("the download was changed", release(digest="sha256:" + "0" * 64), {}),
            ("GitHub gives no fingerprint", release(digest=""), {}),
            ("the download is from somewhere else", release(url="https://example.com/x.zip"), {}),
            ("the release is older", release(version="0.9.0"), {}),
            ("the version makes no sense", release(tag="latest"), {}),
            ("a file points outside the folder", release(files=outside), {}),
            ("the download is not the tool", release(files={"VERSION": "1.10.0\n"}), {}),
            ("the new version does not work here", release(), {"try_out": lambda root: False}),
            ("it is stopped halfway", release(), {"try_out": breaks}),
            ("something unexpected breaks", release(), {"try_out": crashes}),
            ("the download holds saved reports", release(files={**whole, "Exceptions/a.txt": "theirs"}), {}),
            ("the download holds a previous version", release(files={**whole, "previous version/VERSION": "x"}), {})):
        root = tool(name)
        was = read(root)
        code, said = go(root, get, **kw)
        check(f"update: nothing changes when {name}", read(root) == was and "Traceback" not in said, said)
    check("update: nothing was written outside the folder", not list(tmp.rglob("escaped.txt")))

    # The computer stops while files are being replaced, so nothing gets the chance to put them back.
    for name, second, version in (("then the next update fails", {"try_out": lambda root: False}, "1.0.0"),
                                  ("then the next update works", {}, "1.10.0")):
        root = tool(name)
        was, put_back = read(root), update.put_back
        update.put_back = lambda root, why: None
        try:
            go(root, release(), try_out=breaks)
        finally:
            update.put_back = put_back
        mixed = read(root)
        code, said = go(root, release(), **second)
        now = read(root)
        check(f"update: a sudden stop, {name}",
              mixed["scripts/run_transcript.py"] == "new" and ".updating" in mixed and "did not finish" in said
              and ".updating" not in now and now["VERSION"].strip() == version
              and (now == was if version == "1.0.0" else now["scripts/extra.py"] == "new")
              and (root / update.BACKUP / "scripts" / "run_transcript.py").read_text() == "old", f"{said} {now}")

    # A stop while the old copy is being saved leaves the copy that was already there.
    root = tool("copying")
    (root / update.BACKUP).mkdir()
    (root / update.BACKUP / "VERSION").write_text("0.9.0")
    was, copy2 = read(root), update.shutil.copy2

    def full(*a):
        raise OSError(28, "No space left")
    update.shutil.copy2 = full
    try:
        code, said = go(root, release())
    finally:
        update.shutil.copy2 = copy2
    check("update: a full disk changes nothing and keeps the previous copy",
          code == 1 and read(root) == was and (root / update.BACKUP / "VERSION").read_text() == "0.9.0", said)

    # A second update window, opened while the first is busy, changes nothing.
    root, second = tool("two windows"), []

    def busy(where: Path) -> bool:
        second.append(go(where, release(), try_out=lambda r: False))
        return True
    code, said = go(root, release(), try_out=busy)
    check("update: a second window waits its turn",
          code == 0 and second[0][0] == 1 and "Another update window" in second[0][1]
          and (root / "scripts" / "run_transcript.py").read_text() == "new" and ".update-lock" not in read(root), f"{said} {second}")
    # Some network drives have no locks. That must not stop every update.
    lock = __import__("msvcrt" if os.name == "nt" else "fcntl")
    name = "locking" if os.name == "nt" else "flock"
    real, root = getattr(lock, name), tool("no locks")

    def unsupported(*a):
        raise OSError(errno.EOPNOTSUPP, "Operation not supported")
    setattr(lock, name, unsupported)
    try:
        code, said = go(root, release())
    finally:
        setattr(lock, name, real)
    check("update: a drive without locks can still update", code == 0, said)
    (root / "VERSION").write_text("1.0.0")
    (root / ".update-lock").write_text("")
    check("update: a leftover lock file blocks nobody", go(root, release())[0] == 0)

    # Settings are recognized whatever their capital letters.
    root = tool("capitals")
    files = {**whole, "reference/Settings.yaml": "theirs"}
    go(root, release(files=files))
    check("update: settings are kept whatever their capital letters",
          (root / "reference" / "settings.yaml").read_text() == "mine")

    # A file that cannot be replaced: everything already copied goes back.
    root = tool("locked")
    was, place = read(root), update.place

    def locked(src: Path, dest: Path) -> None:
        if dest.name == "run_mac.command" and src.read_text() == "new":
            raise PermissionError(13, "in use")
        place(src, dest)
    update.place = locked
    try:
        code, said = go(root, release())
    finally:
        update.place = place
    check("update: a file in use puts everything back", code == 1 and read(root) == was and "put back" in said, said)
    shutil.rmtree(tmp)
