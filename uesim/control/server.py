"""Unix-socket daemon: one JSON request per connection."""
import argparse
import json
import logging
import os
import socketserver
import threading

from .. import resolve_constants
from . import SOCKET_PATH, commands
from .state import State

LOG = logging.getLogger("controller")


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        req = {}
        try:
            req = json.loads(self.rfile.readline().decode())
            result = commands.execute(self.server.state, req.get("command"), req.get("args", {}))
            response = {"ok": True, "result": result}
        except Exception as exc:
            LOG.exception("Command failed")
            response = {"ok": False, "error": str(exc)}
        self.wfile.write((json.dumps(response, default=str) + "\n").encode())
        if req.get("command") == "close" and response.get("ok"):
            threading.Thread(target=self.server.shutdown, daemon=True).start()


class UnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-c", "--config", default="config.json")
    ap.add_argument("--socket", default=SOCKET_PATH)
    ap.add_argument("-v", "--verbose", action="store_true")
    a = ap.parse_args()
    logging.basicConfig(level=logging.DEBUG if a.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    with open(a.config) as f:
        cfg = json.load(f)
    resolve_constants()
    state = State(cfg)
    if os.path.exists(a.socket):
        os.unlink(a.socket)
    server = UnixServer(a.socket, Handler)
    server.state = state
    os.chmod(a.socket, 0o600)
    try:
        print(state.start(), flush=True)
        LOG.info("Control socket: %s", a.socket)
        server.serve_forever(poll_interval=0.5)
    except KeyboardInterrupt:
        pass
    finally:
        state.close()
        server.server_close()
        if os.path.exists(a.socket):
            os.unlink(a.socket)
