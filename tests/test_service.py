"""Exercise the real Uvicorn lifecycle against a local notification socket."""
import asyncio
import socket

import pytest
import uvicorn
from starlette.applications import Starlette

from mdr_fastmcp import service


@pytest.fixture
def receiver(tmp_path, monkeypatch):
    address = str(tmp_path / "notify")
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.bind(address)
        sock.setblocking(False)
        monkeypatch.setenv("NOTIFY_SOCKET", address)
        yield sock


def test_phase_cannot_signal_readiness(receiver):
    service.notify("Loading\nREADY=1")
    assert receiver.recv(4096) == b"STATUS=Loading READY=1"


def test_standalone(monkeypatch):
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    service.notify("Loading")
    assert not service.enabled()


def test_lifecycle(receiver):
    async def exercise():
        loop = asyncio.get_running_loop()
        config = uvicorn.Config(Starlette(), host="127.0.0.1", port=0, lifespan="on")
        server = service.ServiceServer(config, "Serving")
        task = asyncio.create_task(server.serve())
        try:
            data = await asyncio.wait_for(loop.sock_recv(receiver, 4096), 5)
            assert data == b"STATUS=Serving\nREADY=1"
            assert server.started and server.servers[0].is_serving()
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, 5)
        assert receiver.recv(4096) == b"STATUS=Draining requests\nSTOPPING=1"

    asyncio.run(exercise())


def test_bind_failure_never_signals_ready(receiver):
    with socket.socket() as occupied:
        occupied.bind(("127.0.0.1", 0))
        occupied.listen()
        with pytest.raises(SystemExit) as failure:
            service.run(Starlette(), status="Serving", host="127.0.0.1",
                        port=occupied.getsockname()[1])
        assert failure.value.code != 0
        with pytest.raises(BlockingIOError):
            receiver.recv(4096)
