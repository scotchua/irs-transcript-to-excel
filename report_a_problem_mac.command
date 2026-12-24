#!/bin/bash
# Double-click to report a problem. It opens a form in your browser and sends nothing itself.
# In braces on purpose: an update can replace this file while it is running.
{
cd "$(dirname "$0")" || exit 1
export PYTHONDONTWRITEBYTECODE=1
have_deps () { "$1" -c "import pdfplumber, openpyxl, yaml" >/dev/null 2>&1; }
PY=""
if [ -x "$PWD/.runtime/python/bin/python3" ] && have_deps "$PWD/.runtime/python/bin/python3"; then
  PY="$PWD/.runtime/python/bin/python3"
elif command -v python3 >/dev/null 2>&1 && have_deps python3; then
  PY="$(command -v python3)"
fi
if [ -z "$PY" ]; then
  echo "Please run run_mac.command once first. It finishes setting up the tool."
else
  "$PY" support/report_problem.py
fi
echo
read -r -p "Press Enter to close. "
exit 0
}
