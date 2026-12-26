"""Closing, scanning, selection and export behaviour of the window and the OCR dialog."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

pytest.importorskip("PyQt6.QtWidgets")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QDeadlineTimer, QEventLoop, QSettings  # noqa: E402
from PyQt6.QtGui import QCloseEvent  # noqa: E402
from PyQt6.QtWidgets import QApplication, QFileDialog, QLabel, QMessageBox  # noqa: E402

from doc2md.core.converter import ConversionResult  # noqa: E402
from doc2md.core.ocr_diagnostics import OcrDiagnostics  # noqa: E402
from doc2md.core.ocr_setup import SetupResult  # noqa: E402
from doc2md.gui import main_window as mw  # noqa: E402
from doc2md.gui import ocr_dialog, theme, threads  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
STATUS, DETAIL = mw.COLUMN_STATUS, mw.COLUMN_DETAIL


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.STYLESHEET)
    yield app


@pytest.fixture
def warnings(monkeypatch):
    shown = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda _parent, title, text: shown.append((title, text))))
    return shown


@pytest.fixture
def window(qapp, tmp_path, warnings):
    win = mw.MainWindow(settings=QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat))
    yield win
    win.close()
    win.deleteLater()
    qapp.processEvents()


def _wait(qapp, predicate, timeout_ms=15_000):
    deadline = QDeadlineTimer(timeout_ms)
    while not predicate() and not deadline.hasExpired():
        qapp.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 50)
    assert predicate()


def _files(folder: Path, *names) -> list[Path]:
    folder.mkdir(exist_ok=True)
    for name in names:
        (folder / name).write_text(f"content of {name}", encoding="utf-8")
    return [folder / name for name in names]


def _finish(window, index, *, ok=True, warning="", error="", markdown="# text\n"):
    result = ConversionResult(source=window._files[index], success=ok, markdown=markdown if ok else "",
                              warning=warning or None, error=error or None)
    window._on_file_finished(index, ok, markdown if ok else "", error, warning, result)


# ------------------------------------------------------------------- closing


def test_the_window_closes_when_the_batch_ends_while_it_asks(window, qapp, monkeypatch):
    running = [True]
    monkeypatch.setattr(window, "_is_running", lambda: running[0])

    def answer(*args, **kwargs):
        running[0] = False  # the batch finishes behind the question
        return QMessageBox.StandardButton.Yes

    monkeypatch.setattr(QMessageBox, "question", staticmethod(answer))
    event = QCloseEvent()
    window.closeEvent(event)
    assert event.isAccepted()
    assert window._close_after_cancel is False


def test_quitting_is_not_the_default_answer(window, monkeypatch):
    seen = []
    monkeypatch.setattr(window, "_is_running", lambda: True)
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: seen.append(a) or a[-1]))
    window.closeEvent(QCloseEvent())
    assert seen[0][-1] == QMessageBox.StandardButton.No
    monkeypatch.setattr(window, "_is_running", lambda: False)


def test_closing_during_a_scan_ends_the_scan_and_the_program(tmp_path):
    code = """
import os, sys, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from pathlib import Path
from PyQt6.QtCore import QSettings, QTimer
from doc2md.gui import main_window as mw
def slow(path):
    time.sleep(0.05)
    return mw.FileKind.TEXT
mw._kind_of = slow
real = mw.MainWindow
def make():
    win = real(settings=QSettings(sys.argv[1] + "/s.ini", QSettings.Format.IniFormat))
    QTimer.singleShot(0, lambda: win.add_paths([Path(sys.argv[1]) / "many"]))
    QTimer.singleShot(300, win.close)
    return win
mw.MainWindow = make
sys.exit(mw.run_gui(["x"]))
"""
    _files(tmp_path / "many", *(f"{n}.txt" for n in range(400)))  # 20 s of scanning
    started = time.monotonic()
    done = subprocess.run([sys.executable, "-c", code, str(tmp_path)], cwd=ROOT, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert b"QThread" not in done.stderr
    assert time.monotonic() - started < 12


# ------------------------------------------------------------------ scanning


def test_clear_also_stops_a_running_scan(window, qapp, tmp_path, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(mw, "_kind_of", lambda path: release.wait(5) and mw.FileKind.TEXT or mw.FileKind.TEXT)
    _files(tmp_path / "folder", "a.txt", "b.txt")
    window.add_paths([tmp_path / "folder"])
    assert window.clear_button.isEnabled()
    window.clear_files()
    release.set()
    _wait(qapp, lambda: not threads._RUNNING)
    qapp.processEvents()
    assert window._files == [] and window.file_tree.topLevelItemCount() == 0


def test_a_folder_without_usable_files_says_so(tmp_path):
    _files(tmp_path / "folder", "a.xyz", "b.xyz")
    accepted, rejected = mw.collect_files([tmp_path / "folder"])
    assert accepted == []
    assert "no supported file" in rejected[0][1] and "2" in rejected[0][1]


def test_skipped_rows_can_be_cleared(window, tmp_path):
    window.add_paths(_files(tmp_path / "f", "movie.xyz"))
    assert window.file_tree.topLevelItemCount() == 1
    assert window.clear_button.isEnabled()
    window.clear_files()
    assert window.file_list_stack.currentWidget() is window.drop_zone


# ------------------------------------------------------- selection and rows


def test_the_remaining_row_is_shown_after_clearing_completed(window, tmp_path):
    window.add_paths(_files(tmp_path / "f", "a.txt", "b.txt"))
    _finish(window, 0, markdown="first")
    _finish(window, 1, warning="partly read", markdown="second")
    window.clear_completed()
    assert window.file_tree.currentItem() is window._items[0]
    assert window._current_index == 0
    assert window.preview.toPlainText() == "second"
    assert window.row_copy_button.isEnabled()


def test_a_retry_keeps_showing_the_row_that_is_not_retried(window, tmp_path, monkeypatch):
    window.add_paths(_files(tmp_path / "f", "a.txt", "b.txt"))
    _finish(window, 0, markdown="first")
    _finish(window, 1, ok=False, error="broken")
    window.file_tree.setCurrentItem(window._items[0])
    monkeypatch.setattr(window, "_run_conversion", lambda files: None)
    window.retry_failed()
    assert window.preview.toPlainText() == "first"


def test_a_row_is_drawn_once_when_it_finishes(window, tmp_path, monkeypatch):
    window.add_paths(_files(tmp_path / "f", "a.txt"))
    drawn = []
    monkeypatch.setattr(window, "_show_quality_summary", drawn.append)
    _finish(window, 0)
    assert drawn == [0]


def test_an_old_error_is_not_left_in_the_tooltip(window, tmp_path):
    window.add_paths(_files(tmp_path / "f", "a.txt"))
    _finish(window, 0, ok=False, error="broken")
    assert window._items[0].toolTip(DETAIL) == "broken"
    _finish(window, 0)
    assert window._items[0].toolTip(DETAIL) == ""


def test_the_bridge_leaves_out_warned_documents_like_the_command_line(window, tmp_path):
    window.add_paths(_files(tmp_path / "f", "a.txt", "b.txt"))
    _finish(window, 0)
    _finish(window, 1, warning="OCR unavailable")
    assert [d.name for d in window.build_bridge_payload().documents] == ["a"]


def test_selecting_a_pdf_never_opens_it_in_the_window(window, tmp_path, monkeypatch):
    import pymupdf

    path = tmp_path / "a.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.save(str(path))
    doc.close()
    window.add_paths([path])
    monkeypatch.setattr(pymupdf, "open", lambda *a, **k: pytest.fail("PDF opened on the GUI thread"))
    window.file_tree.setCurrentItem(window._items[0])


# -------------------------------------------------------------------- export


def test_the_chosen_format_is_used_for_every_export(window, tmp_path, monkeypatch, warnings):
    window.add_paths(_files(tmp_path / "f", "a.txt"))
    _finish(window, 0)
    window.format_combo.setCurrentIndex(1)
    asked = []

    def save_as(_parent, _title, path, _filters, chosen):
        asked.extend([path, chosen])
        return str(tmp_path / "all.txt"), chosen

    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(save_as))
    assert window.export_content()
    assert asked[0].endswith("output.txt") and "*.txt" in asked[1]
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(out)))
    assert window.export_each_file()
    assert [p.name for p in out.iterdir()] == ["a.txt"]
    assert json.loads(json.dumps(window.build_quality_report()))[0]["output"] == str(out / "a.txt")


def test_a_failed_export_leaves_the_old_file_alone(window, tmp_path, monkeypatch, warnings):
    window.add_paths(_files(tmp_path / "f", "a.txt"))
    _finish(window, 0, markdown="bad \ud800 character")
    target = tmp_path / "all.md"
    target.write_text("old", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(lambda *a, **k: (str(target), "")))
    assert window.export_content() is False
    assert target.read_text(encoding="utf-8") == "old"
    assert warnings


def test_files_that_could_not_be_exported_are_named(window, tmp_path, monkeypatch, warnings):
    from doc2md.core import exporter

    window.add_paths(_files(tmp_path / "f", "a.txt", "b.txt"))
    _finish(window, 0)
    _finish(window, 1)
    real = exporter.claim_and_publish_text

    def flaky(source, *args):
        if source.name == "b.txt":
            raise OSError("disk full")
        return real(source, *args)

    monkeypatch.setattr(exporter, "claim_and_publish_text", flaky)
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", staticmethod(lambda *a, **k: str(tmp_path / "f")))
    assert window.export_each_file() is True
    assert "b.txt: disk full" in warnings[0][1]


# --------------------------------------------------------------- appearance


def test_review_buttons_use_drawn_icons_and_muted_text_is_muted(window):
    for button in (window.review_prev_button, window.review_next_button, window.open_original_button,
                   window.row_copy_button):
        assert not button.icon().isNull()
        assert "‹" not in button.text() and "›" not in button.text()
    assert theme.icon_svg("chevron_left") != theme.icon_svg("document")
    label = QLabel("x", window)
    label.setObjectName("Muted")
    label.ensurePolished()
    assert label.palette().color(label.foregroundRole()).name().upper() == theme.TEXT_MUTED


def test_backend_label_does_not_promise_thai_it_cannot_read(tmp_path, monkeypatch):
    from doc2md.core import ocr_setup

    binary = tmp_path / "tesseract.exe"
    data = tmp_path / "tessdata"
    data.mkdir()
    (data / "eng.traineddata").write_bytes(b"x" * ocr_setup.MIN_TRAINEDDATA_BYTES)
    monkeypatch.setattr(ocr_setup, "find_tesseract", lambda: str(binary))
    monkeypatch.setattr(ocr_setup, "user_tessdata_dir", lambda: tmp_path / "none")
    monkeypatch.delenv("TESSDATA_PREFIX", raising=False)
    available, message = mw.MainWindow._ocr_backend_status()
    assert available and "Thai" in message and "ready" not in message.lower()
    (data / "tha.traineddata").write_bytes(b"x" * ocr_setup.MIN_TRAINEDDATA_BYTES)
    assert mw.MainWindow._ocr_backend_status() == (True, "Tesseract found (Thai + English)")


# ---------------------------------------------------------------- OCR dialog


def test_results_are_shown_from_the_window_thread(qapp, monkeypatch):
    seen = []
    monkeypatch.setattr(ocr_dialog, "diagnose", lambda **k: OcrDiagnostics(readiness_message="ok"))
    real = ocr_dialog.OcrDiagnosticsDialog._on_succeeded
    monkeypatch.setattr(ocr_dialog.OcrDiagnosticsDialog, "_on_succeeded",
                        lambda self, *a: seen.append(threading.current_thread()) or real(self, *a))
    dialog = ocr_dialog.OcrDiagnosticsDialog()
    _wait(qapp, lambda: seen)
    assert seen == [threading.main_thread()]
    _wait(qapp, lambda: dialog._thread is None)
    dialog.done(0)


def test_buttons_wait_for_the_check(qapp, monkeypatch):
    release = threading.Event()
    monkeypatch.setattr(ocr_dialog, "diagnose", lambda **k: release.wait(5) and OcrDiagnostics(readiness_message="ok"))
    dialog = ocr_dialog.OcrDiagnosticsDialog()
    assert not dialog.install_button.isEnabled() and not dialog.copy_button.isEnabled()
    release.set()
    _wait(qapp, lambda: dialog._thread is None)
    assert dialog.install_button.isEnabled() and dialog.copy_button.isEnabled()
    release.clear()
    dialog.refresh()
    assert dialog.copy_diagnostics() is False  # not the previous answer
    release.set()
    _wait(qapp, lambda: dialog._thread is None)
    dialog.done(0)


def test_a_check_started_while_confirming_stops_the_install(qapp, monkeypatch):
    release = threading.Event()
    release.set()
    monkeypatch.setattr(ocr_dialog, "diagnose", lambda **k: release.wait(5) and OcrDiagnostics(readiness_message="ok"))
    monkeypatch.setattr(ocr_dialog, "install_ocr", lambda progress: pytest.fail("installed during a check"))
    dialog = ocr_dialog.OcrDiagnosticsDialog()
    _wait(qapp, lambda: dialog._thread is None)

    def confirm():
        release.clear()
        dialog.refresh()
        return True

    monkeypatch.setattr(dialog, "_confirm_install", confirm)
    assert dialog.install() is False
    release.set()
    _wait(qapp, lambda: dialog._thread is None)
    dialog.done(0)


def test_the_install_summary_stays_on_screen(qapp, monkeypatch):
    monkeypatch.setattr(ocr_dialog, "diagnose",
                        lambda **k: OcrDiagnostics(readiness_message="ready", detail_lines=["found it"]))
    monkeypatch.setattr(ocr_dialog, "install_ocr", lambda progress: SetupResult(ok=True, steps=["Verified: ok"]))
    dialog = ocr_dialog.OcrDiagnosticsDialog()
    _wait(qapp, lambda: dialog._thread is None)
    monkeypatch.setattr(dialog, "_confirm_install", lambda: True)
    dialog.install()
    _wait(qapp, lambda: not dialog._installing and dialog._thread is None)
    assert "Verified: ok" in dialog.detail_view.toPlainText()
    assert "found it" in dialog.detail_view.toPlainText()
    dialog.done(0)


def test_a_dialog_can_be_destroyed_while_its_check_runs(tmp_path):
    code = """
import os, sys, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication
from doc2md.gui import ocr_dialog, threads
ocr_dialog.diagnose = lambda **k: time.sleep(1.5)
app = QApplication([])
dialog = ocr_dialog.OcrDiagnosticsDialog()
def leave():
    global dialog
    dialog.done(0); dialog.deleteLater(); dialog = None
    QTimer.singleShot(50, app.quit)
QTimer.singleShot(200, leave)
app.exec()
threads.wait_for_all()
"""
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert b"QThread" not in done.stderr
