# Lets the tests import our package from src/ without installing it.
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))


@pytest.fixture(autouse=True)
def no_internet(monkeypatch):
    """Tests must never touch the network (CI runs them offline, and GBIF
    being down must not fail them). Any attempt to connect raises an error."""
    def refuse(*args, **kwargs):
        raise RuntimeError("tests must not use the network")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
