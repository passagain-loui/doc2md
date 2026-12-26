"""The live status strip and the results dashboard."""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PyQt6.QtWidgets")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QSettings  # noqa: E402
from PyQt6.QtWidgets import QApplication, QLabel  # noqa: E402

from doc2md.core.converter import ConversionResult  # noqa: E402
from doc2md.core.quality import QualityMetrics  # noqa: E402
from doc2md.gui import main_window as mw  # noqa: E402
from doc2md.gui import theme, visuals  # noqa: E402
from doc2md.gui.visuals import FileSlot, ResultRow  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.STYLESHEET)
    yield app


@pytest.fixture
def strip(qapp, monkeypatch):
    monkeypatch.setattr(visuals, "motion_allowed", lambda: True)
    widget = visuals.StatusStrip()
    widget.resize(900, widget.height())
    yield widget
    widget.close()
    widget.deleteLater()


@pytest.fixture
def window(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(mw.MainWindow, "_warn", lambda *a: None)
    win = mw.MainWindow(settings=QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    yield win
    win.close()
    win.deleteLater()
    qapp.processEvents()


def _add(window, tmp_path, *names):
    paths = []
    for name in names:
        path = tmp_path / name
        path.write_text(name, encoding="utf-8")
        paths.append(path)
    window.add_paths(paths)


def _finish(window, index, *, ok=True, warning=None, seconds=1.0, quality=None):
    result = ConversionResult(source=window._files[index], success=ok, markdown="text" * 10 if ok else "",
                              warning=warning, error=None if ok else "broken", duration_s=seconds,
                              quality=quality or QualityMetrics())
    window._on_file_finished(index, ok, result.markdown, result.error or "", warning or "", result)


# ----------------------------------------------------------------- the strip


def test_percent_counts_finished_files_and_read_pages(strip):
    strip.set_files([FileSlot("a"), FileSlot("b"), FileSlot("c"), FileSlot("d")])
    strip.start([0, 1, 2, 3])
    assert strip.percent() == 0
    strip.update_file(0, "success")
    strip.update_file(1, "converting", fraction=0.5)
    assert strip.percent() == 37  # never rounded up to work that is not done
    strip.update_file(1, "error")
    assert strip.percent() == 50


def test_percent_of_a_retry_is_about_the_retried_files_only(strip):
    strip.set_files([FileSlot("a", "success"), FileSlot("b", "queued")])
    strip.start([1])
    assert strip.percent() == 0
    strip.update_file(1, "success")
    assert strip.percent() == 100


def test_the_animation_runs_only_while_converting_and_visible(strip, qapp):
    strip.set_files([FileSlot("a")])
    strip.start([0])
    assert not strip.is_animating()  # not shown yet
    strip.show()
    assert strip.is_animating()
    strip.hide()
    assert not strip.is_animating()
    strip.show()
    strip.finish("Done", "")
    assert not strip.is_animating()


def test_no_animation_when_the_system_asks_for_none(strip, monkeypatch):
    monkeypatch.setattr(visuals, "motion_allowed", lambda: False)
    strip.set_files([FileSlot("a")])
    strip.show()
    strip.start([0])
    assert not strip.is_animating()
    assert not strip.grab().isNull()


def test_each_file_has_its_own_segment_with_a_tooltip(strip):
    strip.set_files([FileSlot("a.pdf", "success", seconds=2.0), FileSlot("b.pdf", "error"), FileSlot("c.pdf")])
    rects = strip.segment_rects()
    assert len(rects) == 3
    assert rects[1].left() - rects[0].right() == pytest.approx(2)
    assert strip.slot_at(rects[1].center()).name == "b.pdf"
    tip = strip.tooltip_at(rects[0].center())
    assert "a.pdf" in tip and "Success" in tip and "2.0 s" in tip


def test_thousands_of_files_become_one_bar_by_status(strip):
    strip.set_files([FileSlot(str(n), "error" if n < 500 else "success") for n in range(2000)])
    assert strip.segment_rects() == []
    assert not strip.grab().isNull()
    assert strip.counts() == {"success": 1500, "warning": 0, "error": 500, "queued": 0}


def test_the_file_being_converted_is_not_counted_as_waiting(strip):
    strip.set_files([FileSlot("a", "converting"), FileSlot("b")])
    assert strip.counts()["queued"] == 1


@pytest.mark.parametrize("width", [60, 300, 1600])
def test_painting_works_at_any_width_and_state(strip, width):
    strip.resize(width, strip.height())
    states = ["queued", "converting", "success", "warning", "error"]
    strip.set_files([FileSlot("ไฟล์ภาษาไทย " * 9, s) for s in states])
    assert not strip.grab().isNull()
    strip.start([0, 1])
    strip.set_current("x", "page 1 of 3")
    strip.update_file(1, "converting", fraction=0.3)
    assert not strip.grab().isNull()
    strip.finish("Done", "2 files")
    assert not strip.grab().isNull()


# ------------------------------------------------------------- the dashboard


def test_dashboard_sums_what_was_read(qapp):
    board = visuals.Dashboard()
    assert board.is_empty()
    board.set_rows([
        ResultRow("a.pdf", "success", seconds=30.0, tokens=1000, tables=2, ocr_read=3, review_lines=4),
        ResultRow("b.pdf", "warning", seconds=40.5, tokens=500, tables=1, ocr_empty=1),
        ResultRow("c.pdf", "error", seconds=0.01, ocr_failed=2),
    ])
    assert not board.is_empty()
    assert board.tile_values() == {
        "Files": "3", "Total time": "1 m 11 s", "Tokens": "1,500", "Tables": "3", "OCR pages": "6"}
    assert [r.name for r in board.bars.rows] == ["b.pdf", "a.pdf", "c.pdf"]
    assert board.donut.counts == {"success": 1, "warning": 1, "error": 1}
    assert board.ocr_text.text() == "3 pages read · 1 empty · 2 failed · 4 lines to check"
    board.resize(700, 500)
    assert not board.grab().isNull()
    board.set_rows([ResultRow("a.txt", "success")])
    assert board.ocr_card.isHidden()
    board.set_rows([])
    assert board.is_empty()
    board.deleteLater()


def test_a_bar_tells_its_file_and_numbers_on_hover(qapp):
    bars = visuals.TimeBars()
    bars.resize(500, 200)
    bars.set_rows([ResultRow("long.pdf", "warning", seconds=4.0, tokens=1200), ResultRow("b.txt", "success")])
    tip = bars.tooltip_at(5)
    assert "long.pdf" in tip and "Warning" in tip and "4.0 s" in tip and "1,200" in tip
    assert bars.tooltip_at(5000) == ""
    bars.deleteLater()


@pytest.mark.parametrize("seconds, text", [(0, "0.0 s"), (0.04, "< 0.1 s"), (9.96, "10.0 s"), (59.96, "1 m 00 s"),
                                           (65, "1 m 05 s"), (3725, "1 h 02 m")])
def test_times_are_short(seconds, text):
    assert visuals.format_seconds(seconds) == text


# ------------------------------------------------------------ in the window


def test_the_window_feeds_the_strip_from_the_real_progress(window, tmp_path):
    _add(window, tmp_path, "a.txt", "b.txt")
    strip = window.status_strip
    assert strip.counts()["queued"] == 2
    strip.start([0, 1])
    window._on_file_started(0, "a.txt")
    window._on_page_progress(0, 2, 4)
    assert strip.current == ("a.txt", "page 2 of 4")
    assert 0 < strip.percent() < 50
    _finish(window, 0)
    assert strip.percent() == 50
    _finish(window, 1, ok=False)
    window._on_batch_finished(1, 1, False)
    assert strip.percent() == 100
    assert "1 converted" in strip.title and "1 failed" in strip.title
    assert strip.counts() == {"success": 1, "warning": 0, "error": 1, "queued": 0}


def test_the_dashboard_is_a_tab_beside_the_preview(window, tmp_path):
    tabs = window.result_tabs
    assert [tabs.tabText(i) for i in range(tabs.count())] == ["Markdown Preview", "Dashboard"]
    assert tabs.currentIndex() == 0
    assert window.dashboard.is_empty()
    _add(window, tmp_path, "a.txt", "b.txt")
    _finish(window, 0, seconds=2.0, quality=QualityMetrics(tables_detected=3, ocr_pages_success=2, ocr_review_lines=1))
    _finish(window, 1, warning="partly")
    window._on_batch_finished(2, 0, False)
    assert window.dashboard.tile_values()["Tables"] == "3"
    assert window.dashboard.donut.counts == {"success": 1, "warning": 1, "error": 0}
    window.clear_completed()
    assert window.dashboard.tile_values()["Files"] == "1"
    window.clear_files()
    assert window.dashboard.is_empty()
    assert window.status_strip.counts()["queued"] == 0


def test_a_cancelled_batch_does_not_look_complete(window, tmp_path):
    _add(window, tmp_path, "a.txt", "b.txt")
    window.status_strip.start([0, 1])
    _finish(window, 0)
    window._on_batch_finished(1, 0, True)
    assert window.status_strip.percent() == 50
    assert "Cancelled" in window.status_strip.title


def test_nothing_is_squeezed_in_the_smallest_window(window):
    window.show()
    window.resize(window.minimumSize())
    QApplication.processEvents()
    for widget in (window.output_edit, window.ocr_diagnostics_button, window.preset_combo):
        assert widget.height() >= widget.sizeHint().height()


def test_labels_in_the_settings_card_have_no_box_behind_them(window):
    window.resize(1200, 800)
    image = window.grab().toImage()
    label = next(w for w in window.findChildren(QLabel) if w.text() == "OUTPUT FOLDER")
    corner = label.mapTo(window, label.rect().bottomRight())
    assert image.pixelColor(corner).name().upper() == theme.SURFACE


def test_tokens_are_counted_once_per_text_and_not_while_drawing(monkeypatch, tmp_path):
    from doc2md.core import tokens

    calls = []
    monkeypatch.setattr(tokens, "estimate_tokens", lambda text: calls.append(text) or len(text))
    result = ConversionResult(source=tmp_path, success=True, markdown="abc")
    assert (result.token_estimate, result.token_estimate) == (3, 3)
    assert calls == ["abc"]
    result.markdown = "abcd"  # the CLI may add flags afterwards
    assert result.token_estimate == 4

    source = tmp_path / "a.txt"
    source.write_text("hello", encoding="utf-8")
    calls.clear()
    worker = mw.ConversionWorker([source], {})
    counted = []
    worker.file_finished.connect(lambda *a: counted.append(len(calls)))
    worker.run()
    assert counted == [1]  # already done by the worker, off the GUI thread
