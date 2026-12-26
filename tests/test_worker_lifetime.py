"""A conversion that is over must leave nothing running and nothing waited for."""

import subprocess
import sys
import time
from pathlib import Path

import pytest

from doc2md.core import converter
from doc2md.core.converter import OCR_TIMEOUT_S, Converter, _run_in_process, _wait_for_worker
from doc2md.core.errors import ConversionCancelledError, ConversionTimeoutError
from doc2md.engine.pdf_engine import _report_progress
from tests.helpers import StubProc, StubReceiver

ROOT = Path(__file__).resolve().parent.parent
# Adds a byte to a file for as long as it lives (a minute at most, should the test fail).
BEAT = "import sys, time\nfor _ in range(1200):\n    open(sys.argv[1], 'ab').write(b'.')\n    time.sleep(0.05)"


def child_and_hang(source, options):
    """A worker like OCR: it waits on a program it started."""
    subprocess.Popen([sys.executable, "-c", BEAT, options["beat"]]).wait()


def _payload(beat):
    return {
        "source": "scan.pdf", "options": {"beat": str(beat)},
        "target": ("tests.test_worker_lifetime", "child_and_hang"),
    }


def _wait_until(condition, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def _stopped(beat):
    def quiet():
        before = beat.stat().st_size
        time.sleep(1)
        return beat.stat().st_size == before

    return _wait_until(quiet, 5)


@pytest.mark.skipif(sys.platform != "win32", reason="uses a Windows job object")
def test_a_timeout_also_ends_the_program_the_worker_started(tmp_path):
    beat = tmp_path / "beat"
    with pytest.raises(ConversionTimeoutError):
        _run_in_process(_payload(beat), timeout=6)
    assert beat.exists(), "the child never started: this test proves nothing"
    assert _stopped(beat)


@pytest.mark.skipif(sys.platform != "win32", reason="uses a Windows job object")
def test_the_worker_ends_when_the_program_that_started_it_is_killed(tmp_path):
    beat = tmp_path / "beat"
    script = tmp_path / "parent.py"
    script.write_text(
        f"import sys\nsys.path.insert(0, {str(ROOT)!r})\n"
        "from doc2md.core.converter import _run_in_process\n"
        f"if __name__ == '__main__':\n    _run_in_process({_payload(beat)!r}, timeout=60)\n"
    )
    parent = subprocess.Popen([sys.executable, str(script)], cwd=ROOT)
    try:
        assert _wait_until(beat.exists, 20)
    finally:
        parent.kill()
        parent.wait()
    assert _stopped(beat)


def test_a_stuck_thread_does_not_hold_up_the_exit():
    code = (
        "import time\nfrom doc2md.core import converter\n"
        "converter._execute_payload = lambda payload: time.sleep(20)\n"
        "try:\n    converter._run_in_thread({'source': 'x'}, 0.3)\n"
        "except converter.ConversionTimeoutError:\n    print('timeout')\n"
    )
    started = time.monotonic()
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert "timeout" in done.stdout
    assert time.monotonic() - started < 12


def test_a_worker_that_answered_may_finish_by_itself():
    class Finishing(StubProc):
        joined = None

        def join(self, timeout=None):
            self.joined = timeout
            self._alive = False

    proc = Finishing()
    assert _wait_for_worker(StubReceiver(), proc, "x", 5) == "# stub"
    assert proc.joined and not proc.terminated


@pytest.mark.parametrize("error", [BrokenPipeError(), EOFError(), OSError()])
def test_reading_stops_when_nobody_is_listening(error):
    class Gone:
        def send(self, message):
            raise error

    with pytest.raises(ConversionCancelledError):
        _report_progress({"_progress_sender": Gone()}, 1, 5)


@pytest.mark.parametrize("given, used", [(None, OCR_TIMEOUT_S), (5, 5), (60, 60), (900, 900)])
def test_a_timeout_the_caller_gave_is_kept_for_scans(tmp_path, monkeypatch, given, used):
    path = tmp_path / "a.pdf"
    path.write_bytes(b"%PDF-1.4\n")
    seen = []
    monkeypatch.setattr(converter, "_run_in_process", lambda payload, timeout, *a: seen.append(timeout) or "# x")
    Converter(timeout=given).convert_file(path)
    assert seen == [used]


def test_an_unreadable_file_fails_alone(tmp_path, monkeypatch):
    path = tmp_path / "locked.docx"
    path.write_bytes(b"x")
    real_open = open

    def locked(file, *args, **kwargs):
        if str(file) == str(path):
            raise PermissionError(13, "in use")
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", locked)
    result = Converter().convert_file(path)
    assert not result.success and "in use" in result.error
