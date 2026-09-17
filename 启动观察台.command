#!/bin/zsh
set -eu
cd "${0:A:h}"
if [[ -x /Library/Frameworks/Python.framework/Versions/3.14/bin/python3 ]]; then
  watch_python=/Library/Frameworks/Python.framework/Versions/3.14/bin/python3
else
  watch_python=$(command -v python3)
fi
exec "$watch_python" launcher.py
