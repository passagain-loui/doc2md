"""Background threads that outlive the widget that started them."""

from __future__ import annotations

from PyQt6.QtCore import QObject, QThread

# Destroying a running QThread aborts the process, so it stays referenced here.
_RUNNING: list[tuple[QThread, QObject]] = []


def let_finish(thread: QThread, worker: QObject) -> None:
    """Hold on to a *thread* whose result nobody wants any more until it ends."""
    entry = (thread, worker)
    _RUNNING.append(entry)

    def forget() -> None:
        if entry in _RUNNING:
            thread.wait()
            _RUNNING.remove(entry)

    thread.finished.connect(forget)
    if thread.isFinished():  # it ended before the connection was made
        forget()


def wait_for_all(timeout_ms: int = 10_000) -> bool:
    """Wait for those threads when the program ends; False if one is still stuck."""
    done = all([thread.wait(timeout_ms) for thread, _worker in _RUNNING])
    if done:
        _RUNNING.clear()
    return done
