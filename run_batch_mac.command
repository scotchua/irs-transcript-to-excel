#!/bin/bash
# Batch run: processes every client folder in the transcript inbox and writes one
# workbook per client and tax year, plus Roll-up.xlsx, to the outbox.
# Folders come from reference/batch.yaml (copy batch.yaml.example to start).
#   ./run_batch_mac.command            run now
#   ./run_batch_mac.command --force    reprocess every client
#   ./run_batch_mac.command --quiet    for cron or launchd: short output, no pause
# Nothing is uploaded. Transcripts never leave this machine.
cd "$(dirname "$0")" || exit 1
export PYTHONDONTWRITEBYTECODE=1

QUIET=""
for a in "$@"; do [ "$a" = "--quiet" ] && QUIET=1; done

have_deps () { "$1" -c "import pdfplumber, openpyxl, yaml" >/dev/null 2>&1; }
PY=""
[ -x "$PWD/.runtime/python/bin/python3" ] && have_deps "$PWD/.runtime/python/bin/python3" \
  && PY="$PWD/.runtime/python/bin/python3"
if [ -z "$PY" ] && command -v python3 >/dev/null 2>&1 && have_deps python3; then
  PY="$(command -v python3)"
fi
if [ -z "$PY" ]; then
  echo "No working Python found. Run run_mac.command once first so it can set one up."
  [ -z "$QUIET" ] && read -r -p "Press Enter to close. "
  exit 1
fi

"$PY" scripts/batch_run.py "$@"
RC=$?
echo
[ -z "$QUIET" ] && read -r -p "Done. Press Enter to close. "
exit $RC
