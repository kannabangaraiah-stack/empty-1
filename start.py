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

if not (3, 10) <= sys.version_info[:2] <= (3, 14):
    sys.exit(f"This app does not work with Python {sys.version_info[0]}.{sys.version_info[1]} yet. "
             "Install Python 3.13 from\nhttps://www.python.org/downloads/release/python-31317/\n"
             "then start the app again. You can keep the other version.")
if not PYTHON.exists() or not STAMP.exists() or STAMP.read_text() != WANTED:
    print("Setting up. This happens once and needs the internet...", flush=True)
    try:
        venv.create(ENV, with_pip=True, clear=True)  # also repairs a setup that was interrupted
    except (OSError, subprocess.CalledProcessError) as e:
        sys.exit(f"Setup could not prepare the folder {ENV}: {e}")
    if subprocess.call([str(PYTHON), "-m", "pip", "install", "--disable-pip-version-check",
                        "-q", "-r", str(ROOT / "requirements.txt")]):
        sys.exit("Setup did not finish. The lines above say why. If they mention a connection, "
                 "check your internet and try again.")
    STAMP.write_text(WANTED)
try:
    sys.exit(subprocess.call([str(PYTHON), "-m", "captioner"], cwd=ROOT))
except KeyboardInterrupt:
    pass
