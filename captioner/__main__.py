import json
import socket
import threading
import urllib.request
import webbrowser

import uvicorn

from .config import DATA_DIR
from .server import create_app


def free_port(first=8765):
    for port in range(first, first + 20):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)):
                return port
    raise SystemExit("No free port was found. Close other copies of the app and try again.")


def running(first=8765):
    """The address of a copy that already uses the same files. Two copies would overwrite
    each other's edits."""
    direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for port in range(first, first + 20):
        with socket.socket() as s:
            s.settimeout(.1)
            if s.connect_ex(("127.0.0.1", port)):
                continue
        address = f"http://127.0.0.1:{port}"
        try:
            with direct.open(address + "/api/app", timeout=3) as answer:
                if json.load(answer)["data"] == str(DATA_DIR.resolve()):
                    return address
        except (OSError, ValueError, KeyError, TypeError):
            pass  # some other program
    return None


if __name__ == "__main__":
    address = running()
    if address:
        print(f"\n  The app is already running. Opening {address}\n", flush=True)
        webbrowser.open(address)
        raise SystemExit
    port = free_port()
    address = f"http://127.0.0.1:{port}"
    print(f"\n  Open {address} in your browser.\n  Keep this window open. Close it to stop.\n",
          flush=True)
    threading.Timer(1.5, webbrowser.open, [address]).start()
    uvicorn.run(create_app(), host="127.0.0.1", port=port, log_level="warning")
