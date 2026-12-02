"""İş deposu kilidi: kapanış, kilit bırakma reddedilse de tutamacı sızdırmaz."""

from __future__ import annotations

import importlib
import os
from pathlib import Path

import pytest

from artemis.tools.code_agent_store_lock import StoreOwnership


def test_close_releases_handle_even_if_unlock_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "code_agent.lock"
    ownership = StoreOwnership(path)
    if os.name == "nt":
        msvcrt = importlib.import_module("msvcrt")
        real = msvcrt.locking

        def failing_locking(fd: int, mode: int, nbytes: int) -> None:
            if mode == msvcrt.LK_UNLCK:
                raise PermissionError(13, "Permission denied")
            real(fd, mode, nbytes)

        monkeypatch.setattr(msvcrt, "locking", failing_locking)
    else:
        fcntl = importlib.import_module("fcntl")
        real_flock = fcntl.flock

        def failing_flock(fd: int, op: int) -> None:
            if op == fcntl.LOCK_UN:
                raise PermissionError(13, "Permission denied")
            real_flock(fd, op)

        monkeypatch.setattr(fcntl, "flock", failing_flock)

    ownership.close()
    assert ownership._stream.closed
    ownership.close()  # ikinci kapanış sessiz
    monkeypatch.undo()
    # Tutamaç kapandığı için kilit bırakılmıştır; yeni sahiplik alınabilir.
    StoreOwnership(path).close()
