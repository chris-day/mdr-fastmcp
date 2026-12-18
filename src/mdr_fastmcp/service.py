"""Optional systemd notifications for a foreground Uvicorn server."""
import logging
import os
import socket

import uvicorn


def enabled() -> bool:
    return bool(os.environ.get("NOTIFY_SOCKET"))


def notify(message: str, *, state: str = "") -> None:
    """Send one datagram, keeping arbitrary phase text inside STATUS."""
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    if address.startswith("@"):
        address = "\0" + address[1:]
    text = " ".join(message.replace("\0", " ").splitlines())[:1024]
    payload = f"STATUS={text}"
    if state:
        payload += f"\n{state}=1"
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.settimeout(1)
            sock.sendto(payload.encode("utf-8", errors="replace"), address)
    except OSError as exc:
        # A missing manager must not interrupt graceful shutdown.
        logging.getLogger("uvicorn.error").warning("Notification failed: %s", exc)


class ServiceServer(uvicorn.Server):
    def __init__(self, config, status):
        super().__init__(config)
        self.status = status

    async def main_loop(self):
        # Uvicorn enters this loop only after lifespan startup and bind.
        notify(self.status, state="READY")
        try:
            await super().main_loop()
        finally:
            notify("Draining requests", state="STOPPING")


def run(app, *, status, **kwargs):
    if not enabled():
        return uvicorn.run(app, **kwargs)
    server = ServiceServer(uvicorn.Config(app, lifespan="on", **kwargs), status)
    server.run()
    if not server.started:
        raise RuntimeError("MCP listener failed to start")
