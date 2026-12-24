#!/bin/bash
# Double-click this. It sets itself up on first run and needs no admin password.
# Nothing is uploaded. Transcripts never leave this machine.
cd "$(dirname "$0")" || exit 1

PYTAG="20260728"          # python-build-standalone release, bump both together
PYVER="3.12.13"
RT="$PWD/.runtime"
PYEXE="$RT/python/bin/python3"

case "$(uname -s)-$(uname -m)" in
  Darwin-arm64)  TRIPLE="aarch64-apple-darwin" ;;
  Darwin-x86_64) TRIPLE="x86_64-apple-darwin" ;;
  Linux-x86_64)  TRIPLE="x86_64-unknown-linux-gnu" ;;
  Linux-aarch64) TRIPLE="aarch64-unknown-linux-gnu" ;;
  *) echo "Unsupported platform: $(uname -s)-$(uname -m)"; read -r -p "Press Enter. "; exit 1 ;;
esac
ASSET="cpython-${PYVER}+${PYTAG}-${TRIPLE}-install_only.tar.gz"
URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PYTAG}/cpython-${PYVER}%2B${PYTAG}-${TRIPLE}-install_only.tar.gz"

# Shared installs: several users run from one folder, so do not scatter
# bytecode caches into it and do not race on them.
export PYTHONDONTWRITEBYTECODE=1

have_deps () { "$1" -c "import pdfplumber, openpyxl, yaml" >/dev/null 2>&1; }

# 1. Private runtime from a previous run.
if [ -x "$PYEXE" ] && have_deps "$PYEXE"; then PY="$PYEXE"; fi

# 2. A system Python that already has what we need. Nothing to install.
if [ -z "$PY" ] && command -v python3 >/dev/null 2>&1 && have_deps python3; then
  PY="$(command -v python3)"
fi

# 3. Set up a private Python inside this folder. No admin, no PATH changes,
#    no interference with any other Python on the machine. Delete .runtime to undo.
if [ -z "$PY" ] && [ ! -w "$PWD" ]; then
  echo "This copy is installed read-only for shared use, and the Python it needs"
  echo "is not available or is missing packages."
  echo
  echo "This is not something to fix yourself. Tell whoever maintains this tool that"
  echo "the shared install can no longer find a working Python."
  read -r -p "Press Enter to close. "; exit 1
fi

if [ -z "$PY" ]; then
  echo "First run setup. This takes a minute or two and happens only once."
  echo "Installing a private copy of Python inside this folder. No password needed."
  echo
  mkdir -p "$RT"

  # IT can pre-stage the archive so no machine needs GitHub access:
  #   put it in runtime-cache/ or set TRANSCRIPT_PY_ARCHIVE=/path/to/archive.tar.gz
  SRC=""
  [ -n "$TRANSCRIPT_PY_ARCHIVE" ] && [ -f "$TRANSCRIPT_PY_ARCHIVE" ] && SRC="$TRANSCRIPT_PY_ARCHIVE"
  [ -z "$SRC" ] && [ -f "runtime-cache/$ASSET" ] && SRC="runtime-cache/$ASSET"

  if [ -n "$SRC" ]; then
    echo "Using staged runtime: $SRC"
    cp "$SRC" "$RT/py.tar.gz"
  else
    echo "Downloading Python ${PYVER} (about 25 MB)..."
    curl -fL --retry 3 --progress-bar -o "$RT/py.tar.gz" "$URL" || {
      rm -rf "$RT"
      echo
      echo "Download failed. Either this machine has no internet, or a network firewall"
      echo "blocks github.com. Ask IT to stage this file on a share:"
      echo "   $ASSET"
      echo "then drop it in a folder named runtime-cache next to this script."
      read -r -p "Press Enter to close. "; exit 1; }
  fi

  tar -xzf "$RT/py.tar.gz" -C "$RT" || { rm -rf "$RT"; echo "Extract failed."; read -r -p "Press Enter. "; exit 1; }
  rm -f "$RT/py.tar.gz"

  echo "Installing the three packages this tool needs..."
  if ! "$PYEXE" -m pip install --quiet --disable-pip-version-check \
        pdfplumber==0.11.10 openpyxl==3.1.5 pyyaml==6.0.3 > "$RT/setup.log" 2>&1; then
    echo "Package install failed. Details:"; cat "$RT/setup.log"
    echo "If a network firewall blocks pypi.org, ask IT for a pip index URL or a wheel folder."
    rm -rf "$RT"; read -r -p "Press Enter. "; exit 1
  fi

  have_deps "$PYEXE" || { rm -rf "$RT"; echo "Setup verification failed."; read -r -p "Press Enter. "; exit 1; }
  PY="$PYEXE"
  echo "Setup complete. Future runs start immediately."
  echo
fi

# Adds "IRS Transcript to Excel" to the desktop with the app icon, once.
# Never blocks the run. Skipped on a read-only shared install or when a file named
# no-desktop-shortcut sits in this folder. Recreated if this folder moves; not
# recreated if the user deletes it (delete .shortcut-path to get it back).
ensure_shortcut () {
  [ -f "$PWD/no-desktop-shortcut" ] && return 0
  [ -w "$PWD" ] || return 0
  local mark="$PWD/.shortcut-path"
  [ -f "$mark" ] && [ "$(cat "$mark")" = "$PWD" ] && return 0
  local desk="$HOME/Desktop"
  [ -d "$desk" ] || return 0
  # A small launcher file rather than a symlink: a symlink would make the real
  # launcher think it lives on the Desktop and look for its files there.
  local link="$desk/IRS Transcript to Excel.command"
  {
    printf '#!/bin/bash\n'
    printf '# Desktop shortcut for IRS Transcript to Excel. Safe to delete.\n'
    printf 'exec %q/run_mac.command "$@"\n' "$PWD"
  } > "$link" 2>/dev/null || { echo "Could not add a desktop shortcut. The tool still works from this folder."; return 0; }
  chmod +x "$link"
  if command -v osascript >/dev/null 2>&1 && [ -f "$PWD/assets/app.png" ]; then
    ICON="$PWD/assets/app.png" LINK="$link" osascript -l JavaScript -e '
      ObjC.import("AppKit");
      var env = $.NSProcessInfo.processInfo.environment;
      var img = $.NSImage.alloc.initWithContentsOfFile(ObjC.unwrap(env.objectForKey("ICON")));
      $.NSWorkspace.sharedWorkspace.setIconForFileOptions(img, ObjC.unwrap(env.objectForKey("LINK")), 0);
    ' >/dev/null 2>&1
  fi
  printf '%s' "$PWD" > "$mark"
  echo "Added \"IRS Transcript to Excel\" to your desktop. Use that from now on."
  echo
}

# Double-click launches only. Command-line users get no desktop surprises.
[ $# -eq 0 ] && ensure_shortcut

"$PY" scripts/run_transcript.py "$@"
echo
read -r -p "Done. Press Enter to close. "
