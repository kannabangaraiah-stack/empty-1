#!/bin/bash
cd "$(dirname "$0")" || exit 1
# Prefer a Python version that this app supports, also when a newer one is installed.
for v in 3.13 3.14 3.12 3.11 3.10; do
  command -v "python$v" >/dev/null && exec "python$v" start.py
done
exec python3 start.py
