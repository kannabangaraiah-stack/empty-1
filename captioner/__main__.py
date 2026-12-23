import socket
import threading
import webbrowser

import uvicorn

from .server import create_app


def free_port(first=8765):
    for port in range(first, first + 20):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)):
                return port
    raise SystemExit("No free port was found. Close other copies of the app and try again.")


if __name__ == "__main__":
    port = free_port()
    address = f"http://127.0.0.1:{port}"
    print(f"\n  Open {address} in your browser.\n  Keep this window open. Close it to stop.\n",
          flush=True)
    threading.Timer(1.5, webbrowser.open, [address]).start()
    uvicorn.run(create_app(), host="127.0.0.1", port=port, log_level="warning")
