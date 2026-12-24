#!/usr/bin/env python3
"""
Check for updates. Runs only when someone double-clicks "check_for_updates".

It asks GitHub for the newest release, shows its number, and asks before changing anything.
Then it downloads the release, checks it against the fingerprint GitHub publishes for it,
keeps a copy of the current files in "Previous version", copies the new files in, and tries
the new version on a made-up transcript. If anything fails, it puts the old files back. If the
computer stops partway, the next run puts them back first.

Nothing about you, your files, or your clients is sent. It only downloads.
"""
from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import zipfile
from contextlib import contextmanager
from pathlib import Path, PurePosixPath

REPO = "scotchua/irs-transcript-to-excel"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
DOWNLOADS = f"https://github.com/{REPO}/releases/download/"
ROOT = Path(__file__).resolve().parent.parent
BACKUP = "Previous version"
# The user's own settings. An update never replaces these.
KEEP = {"reference/settings.yaml", "reference/batch.yaml", "reference/report-folder.txt"}
OFF_LIMITS = {"exceptions", "previous version", ".runtime", ".updating", ".update-lock"}     # never the tool's own files
MARK = ".updating"      # there while files are being replaced; lists what to put back
MUST_HAVE = {"VERSION", "scripts/run_transcript.py", "reference/field_map.yaml", "support/update.py"}


class Problem(Exception):
    """Something to tell the user in plain words."""


def fetch(url: str, dest: Path) -> None:
    """Download with curl, which comes with Windows and Mac and uses the computer's own
    certificates, so it also works behind most office firewalls."""
    curl = shutil.which("curl")
    if not curl:
        raise Problem("This computer has no curl program, which the update needs. Ask IT to update Windows.")
    # No --retry: with it, some versions of curl report success when the page does not exist.
    done = subprocess.run([curl, "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                           "--connect-timeout", "20", "--max-time", "300", "-o", str(dest), url],
                          capture_output=True, text=True, errors="replace")
    if done.returncode == 22 or (done.returncode == 0 and not dest.exists()):
        raise Problem("GitHub answered, but had no update to give. Try again later.")
    if done.returncode:
        raise Problem("Could not reach GitHub. Check the internet connection, or ask IT whether github.com "
                      "is blocked.")


def number(version: str) -> tuple[int, ...]:
    m = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", version.strip())
    if not m:
        raise Problem(f"Could not read the version number {version.strip()[:40]!r}.")
    return tuple(int(n) for n in m.groups())


def newest(work: Path, get, system: str) -> dict:
    """The newest release: its version, and the download for this kind of computer."""
    get(LATEST, work / "latest.json")
    try:
        info = json.loads((work / "latest.json").read_text(encoding="utf-8"))
        version = ".".join(map(str, number(info["tag_name"])))
        asset = next(a for a in info["assets"] if a["name"] == f"TranscriptToExcel-{version}-{system}.zip")
        url, digest = asset["browser_download_url"], asset.get("digest") or ""
    except (ValueError, KeyError, TypeError, AttributeError, StopIteration):
        raise Problem("GitHub's answer was not what this tool expected. Try again later.") from None
    if not url.startswith(DOWNLOADS) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
        raise Problem("The download could not be verified, so nothing was changed.")
    return {"version": version, "url": url, "sha256": digest[7:]}


def unpack(archive: Path, release: dict, dest: Path) -> dict[str, Path]:
    """Check the download, unpack it, and return its files by their place in the tool folder."""
    if hashlib.sha256(archive.read_bytes()).hexdigest() != release["sha256"]:
        raise Problem("The download did not arrive intact, so nothing was changed. Try again.")
    files = {}
    try:
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                parts = PurePosixPath(info.filename).parts
                if len(parts) < 2 or ".." in parts or info.filename.startswith("/") or re.search(r'[\\:]', info.filename):
                    raise Problem("The download has a file in an unexpected place, so nothing was changed.")
                if parts[1].casefold() in OFF_LIMITS:
                    raise Problem("The download would replace files that are yours, so nothing was changed.")
                rel = "/".join(parts[1:])
                files[rel] = dest / rel
                files[rel].parent.mkdir(parents=True, exist_ok=True)
                files[rel].write_bytes(z.read(info))
    except zipfile.BadZipFile:
        raise Problem("The download could not be opened, so nothing was changed. Try again.") from None
    if not MUST_HAVE <= set(files) or files["VERSION"].read_text(encoding="utf-8").strip() != release["version"]:
        raise Problem("The download is not a complete copy of the tool, so nothing was changed.")
    return files


def place(src: Path, dest: Path) -> None:
    """Copy one file so that it is never seen half written."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".updating-new")
    try:
        shutil.copyfile(src, part)
        if dest.suffix == ".command":
            part.chmod(0o755)
        os.replace(part, dest)
    finally:
        part.unlink(missing_ok=True)


def works(root: Path) -> bool:
    """Run the new version on a made-up transcript."""
    try:
        return subprocess.run([sys.executable, "-B", str(root / "scripts" / "run_transcript.py"), "--self-test"],
                              cwd=root, capture_output=True, timeout=180).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def save_copy(old: list[str], root: Path) -> None:
    """Keep the current files in "Previous version". The copy already there stays until the new one is complete."""
    backup, fresh, older = root / BACKUP, root / (BACKUP + " new"), root / (BACKUP + " old")
    shutil.rmtree(fresh, ignore_errors=True)
    for rel in old:
        (fresh / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(root / rel, fresh / rel)
    if backup.exists():
        shutil.rmtree(older, ignore_errors=True)
        backup.rename(older)
    try:
        fresh.rename(backup)
    except OSError:
        if older.exists():
            older.rename(backup)
        raise
    shutil.rmtree(older, ignore_errors=True)


def put_back(root: Path, why: str) -> None:
    """Undo a half-done update from "Previous version". The mark stays until every file is back."""
    try:
        before = signal.signal(signal.SIGINT, signal.SIG_IGN)       # Ctrl+C must not stop this part
    except ValueError:
        before = None
    stuck = False
    try:
        todo = json.loads((root / MARK).read_text(encoding="utf-8"))
        for rel in todo["replaced"] + todo["added"]:
            try:
                if rel in todo["replaced"]:
                    place(root / BACKUP / rel, root / rel)
                else:
                    (root / rel).unlink(missing_ok=True)
            except OSError:
                stuck = True
        if not stuck:
            (root / MARK).unlink()
    except (OSError, ValueError, KeyError, TypeError):
        stuck = True
    finally:
        if before is not None:
            signal.signal(signal.SIGINT, before)
    if stuck:
        raise Problem(f"{why} Some old files could not be put back. Close the tool's other windows and double-click "
                      f"check_for_updates again. If that does not work, copy everything in the {BACKUP!r} folder back "
                      f"into the tool's folder and delete the file named {MARK}.")


def install(files: dict[str, Path], root: Path, try_out=works) -> None:
    new = {rel: src for rel, src in files.items() if not (rel.casefold() in KEEP and (root / rel).exists())}
    old = [rel for rel in new if (root / rel).exists()]
    try:
        save_copy(old, root)
        listing = root / (MARK + "-new")
        listing.write_text(json.dumps({"replaced": old, "added": [r for r in new if r not in old]}), encoding="utf-8")
        os.replace(listing, root / MARK)
    except OSError as e:
        raise Problem(f"Could not save a copy of the current version, so nothing was changed. ({e.strerror})") from None
    try:
        # VERSION goes last, so a half-finished copy never claims to be the new version.
        for rel in sorted(new, key=lambda r: r == "VERSION"):
            place(new[rel], root / rel)
        if try_out(root):
            (root / MARK).unlink()
            return
        why = "The new version did not pass its check on this computer."
    except OSError as e:
        why = f"A file could not be replaced. Close the tool's other windows and try again. ({e.strerror})"
    except KeyboardInterrupt:
        why = "The update was stopped."
    except Exception:
        why = "Something unexpected went wrong."
    put_back(root, why)
    raise Problem(f"{why} The version you had was put back.")


def can_write(root: Path) -> bool:
    try:
        with tempfile.TemporaryFile(dir=root):
            return True
    except OSError:
        return False


@contextmanager
def only_one(root: Path):
    """Two updates at once could mix versions. Yields False when another update window is busy here.
    The computer drops the lock by itself if this program stops, so a leftover file never blocks anyone."""
    path = root / ".update-lock"
    try:
        f = open(path, "a")
    except OSError:
        yield True                      # a shared copy that cannot be changed; can_write says so later
        return
    try:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                yield False
                return                  # any other error: this drive has no locks, so go on without one
        yield True
    finally:
        f.close()
    try:
        path.unlink()
    except OSError:
        pass


def main(root: Path = ROOT, get=fetch, ask=input, try_out=works, system: str = "") -> int:
    with only_one(root) as alone:
        if not alone:
            print("Another update window is already open for this tool. Finish or close it, then try again.")
            return 1
        return update(root, get, ask, try_out, system)


def update(root: Path, get, ask, try_out, system: str) -> int:
    system = system or ("Windows" if os.name == "nt" else "Mac")
    work = None
    try:
        if (root / MARK).exists():
            put_back(root, "The last update did not finish.")
            print("The last update did not finish, so the version you had was put back.\n")
        have = (root / "VERSION").read_text(encoding="utf-8").strip()
        print(f"You have version {have}. Checking for a newer one...")
        work = Path(tempfile.mkdtemp())
        release = newest(work, get, system)
        if number(release["version"]) <= number(have):
            print("You have the newest version. Nothing to do.")
            return 0
        print(f"\nVersion {release['version']} is available.")
        print(f"What changed: https://github.com/{REPO}/releases")
        if not can_write(root):
            raise Problem("This is a shared copy that you cannot change. Tell whoever looks after it that an "
                          "update is available.")
        if ask("\nClose the tool's other windows first. Your settings are kept.\nUpdate now? Type Y and press Enter: ").strip().lower() not in ("y", "yes"):
            print("Nothing was changed.")
            return 0
        print("Updating. This takes about a minute...")
        get(release["url"], work / "new.zip")
        install(unpack(work / "new.zip", release, work / "new"), root, try_out)
        print(f"\nDone. You now have version {release['version']}.")
        print(f"The version you had is in the {BACKUP!r} folder. To go back, copy its contents over this folder.")
        return 0
    except Problem as e:
        print(f"\n{e}")
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nStopped partway. Double-click check_for_updates again to put your version back."
              if (root / MARK).exists() else "\nStopped. Nothing was changed.")
        return 1
    except OSError as e:
        print(f"\nThe update could not finish. ({e.strerror})")
        return 1
    finally:
        if work:                        # a temporary file that will not go away is not a failed update
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
