"""Sets everything up the first time, then opens the app."""
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".venv"
PYTHON = ENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
WANTED = (ROOT / "requirements.txt").read_text()
STAMP = ENV / "installed.txt"

if sys.version_info < (3, 10):
    sys.exit("Please install Python 3.10 or newer from python.org, then try again.")
if not STAMP.exists() or STAMP.read_text() != WANTED:
    print("Setting up. This happens once and needs the internet...", flush=True)
    if not PYTHON.exists():
        venv.create(ENV, with_pip=True)
    if subprocess.call([str(PYTHON), "-m", "pip", "install", "--disable-pip-version-check",
                        "-q", "-r", str(ROOT / "requirements.txt")]):
        sys.exit("Setup did not finish. Check your internet connection and try again.")
    STAMP.write_text(WANTED)
try:
    sys.exit(subprocess.call([str(PYTHON), "-m", "captioner"], cwd=ROOT))
except KeyboardInterrupt:
    pass
