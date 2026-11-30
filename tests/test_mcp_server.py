"""The doc2md MCP server: protocol lines, convert_file, and the stdout rule."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import types
from pathlib import Path

import pytest

import doc2md
from doc2md import mcp_server
from doc2md.core.config import load_config as real_load_config
from doc2md.core.converter import ConversionResult, Converter

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(autouse=True)
def _no_home_config(tmp_path, monkeypatch):
    """Never read the real doc2md.toml of the machine running the tests."""
    empty = tmp_path / "empty-home"
    empty.mkdir()
    monkeypatch.setattr(
        mcp_server, "load_config",
        lambda search_paths=None, on_error=None: real_load_config(search_paths=(empty,)),
    )


def call(args):
    return mcp_server.convert_tool(args)


def run_lines(*messages):
    out = io.BytesIO()
    raw = b"".join(
        (m if isinstance(m, bytes) else json.dumps(m, ensure_ascii=False).encode("utf-8")) + b"\n"
        for m in messages
    )
    mcp_server.serve(io.BytesIO(raw), out)
    return [json.loads(line) for line in out.getvalue().decode("utf-8").splitlines()]


def test_initialize_ping_and_tools_list():
    init, ping, tools = run_lines(
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
        {"jsonrpc": "2.0", "id": 2, "method": "ping"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
    )
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert init["result"]["serverInfo"] == {"name": "doc2md", "version": doc2md.__version__}
    assert init["result"]["capabilities"] == {"tools": {}}
    assert ping == {"jsonrpc": "2.0", "id": 2, "result": {}}
    [tool] = tools["result"]["tools"]
    assert tool["name"] == "convert_file" and "files" in tool["inputSchema"]["properties"]


def test_notification_gets_no_answer_and_unknown_method_errors():
    answers = run_lines(
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 7, "method": "resources/list"},
    )
    assert len(answers) == 1
    assert answers[0]["id"] == 7 and answers[0]["error"]["code"] == -32601


def test_junk_line_is_skipped_and_next_request_answered():
    answers = run_lines(b"not json", b"[1, 2]", b"", {"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert answers == [{"jsonrpc": "2.0", "id": 1, "result": {}}]


def test_unknown_tool_is_a_jsonrpc_error():
    [answer] = run_lines(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "nope", "arguments": {}}}
    )
    assert answer["error"] == {"code": -32602, "message": "Unknown tool: nope"}


def test_tools_call_wraps_the_payload_as_text(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("hello", encoding="utf-8")
    [answer] = run_lines(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
         "params": {"name": "convert_file", "arguments": {"files": [str(f)]}}}
    )
    result = answer["result"]
    assert result["isError"] is False
    assert json.loads(result["content"][0]["text"])["markdown"].count("hello") == 1


def test_thai_text_file_with_thai_name(tmp_path):
    f = tmp_path / "รายงานประจำปี.txt"
    f.write_text("สวัสดีครับ\nนี่คือข้อความทดสอบ", encoding="utf-8")
    is_error, payload = call({"files": [str(f)]})
    assert is_error is False
    assert "สวัสดีครับ" in payload["markdown"]
    assert payload["truncated"] is False
    assert payload["source"] == str(f)
    assert payload["chars"] == len(payload["markdown"])
    assert "warning" not in payload


def test_csv_becomes_a_markdown_table(tmp_path):
    f = tmp_path / "t.csv"
    f.write_text("ชื่อ,จำนวน\nแอปเปิล,3\nส้ม,5\n", encoding="utf-8")
    is_error, payload = call({"files": [str(f)]})
    assert is_error is False
    assert "| ชื่อ | จำนวน |" in payload["markdown"]
    assert payload["kind"] == "csv"


def test_source_is_the_argument_exactly_as_received(tmp_path):
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    odd = str(tmp_path / "." / "a.txt")
    _, payload = call({"files": [odd]})
    assert payload["source"] == odd


def test_missing_file(tmp_path):
    is_error, payload = call({"files": [str(tmp_path / "nope.txt")]})
    assert is_error is True
    assert payload == {"error": {"code": "file-not-found", "message": "ไม่พบไฟล์นี้"}}


def test_a_folder_is_not_a_file(tmp_path):
    is_error, payload = call({"files": [str(tmp_path)]})
    assert is_error and payload["error"]["code"] == "file-not-found"


def test_audio_is_unsupported(tmp_path):
    f = tmp_path / "x.mp3"
    f.write_bytes(b"ID3\x03\x00\x00\x00\x00\x00\x00")
    is_error, payload = call({"files": [str(f)]})
    assert is_error is True
    assert payload["error"] == {"code": "unsupported-type", "message": "doc2md อ่านไฟล์ชนิดนี้ไม่ได้"}


@pytest.mark.parametrize(
    "args",
    [{}, {"files": []}, {"files": ["a", "b"]}, {"files": "a"}, {"files": [3]}, {"files": [""]}, None],
)
def test_files_must_be_exactly_one_string(args):
    is_error, payload = call(args)
    assert is_error is True
    assert payload["error"] == {"code": "invalid-argument", "message": "ต้องระบุไฟล์หนึ่งไฟล์"}


def test_truncation_cuts_at_a_line_end(tmp_path, monkeypatch):
    f = tmp_path / "long.txt"
    lines = [f"บรรทัดที่ {i:02d} มีข้อความ" for i in range(20)]
    f.write_text("\n".join(lines), encoding="utf-8")
    full = len(Converter().convert_file(f).markdown)
    monkeypatch.setattr(mcp_server, "MAX_MARKDOWN_CHARS", 50)
    is_error, payload = call({"files": [str(f)]})
    assert is_error is False
    assert payload["truncated"] is True
    assert payload["chars"] == full > 50
    assert 0 < len(payload["markdown"]) <= 50
    assert payload["markdown"].split("\n")[-1] in lines  # the last kept line is whole


class _Waiting:
    """A converter that only stops when its cancel event is set."""

    def __init__(self, **kw):
        self.cancel_event = kw["cancel_event"]

    def convert_file(self, path):
        self.cancel_event.wait(10)
        return ConversionResult(source=Path(path), success=False, error=f"{path}: cancelled")


def test_deadline_gives_timeout_and_stops_the_timer(tmp_path, monkeypatch):
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    monkeypatch.setattr(mcp_server, "CALL_DEADLINE_S", 0.2)
    monkeypatch.setattr(mcp_server, "Converter", _Waiting)
    is_error, payload = call({"files": [str(f)]})
    assert is_error is True
    assert payload["error"] == {"code": "timeout", "message": "ใช้เวลาแปลงนานเกิน 5 นาที จึงหยุด"}


def test_timer_is_cancelled_when_the_call_finishes(tmp_path, monkeypatch):
    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    monkeypatch.setattr(mcp_server, "CALL_DEADLINE_S", 3600.0)
    call({"files": [str(f)]})
    for t in [t for t in threading.enumerate() if isinstance(t, threading.Timer)]:
        t.join(2)  # a cancelled timer thread ends at once
        assert not t.is_alive()


class _Failing:
    error = ""

    def __init__(self, **kw):
        pass

    def convert_file(self, path):
        return ConversionResult(source=Path(path), success=False, error=type(self).error, kind="pdf")


@pytest.mark.parametrize(
    "error, code, message",
    [
        ("Password-protected PDF cannot be converted: C:/secret/a.pdf", "password-protected", "ไฟล์นี้ตั้งรหัสผ่านไว้"),
        ("file is encrypted", "password-protected", "ไฟล์นี้ตั้งรหัสผ่านไว้"),
        ("No engine registered for pdf", "unsupported-type", "doc2md อ่านไฟล์ชนิดนี้ไม่ได้"),
        ("boom at C:/secret/a.pdf", "internal", "แปลงไฟล์ไม่สำเร็จ"),
    ],
)
def test_failure_mapping_keeps_the_raw_error_on_stderr(tmp_path, monkeypatch, capsys, error, code, message):
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1.4")
    _Failing.error = error
    monkeypatch.setattr(mcp_server, "Converter", _Failing)
    is_error, payload = call({"files": [str(f)]})
    assert is_error is True
    assert payload["error"] == {"code": code, "message": message}
    assert "C:/secret" not in json.dumps(payload, ensure_ascii=False)
    assert error in capsys.readouterr().err


def test_warning_is_passed_on_one_line_and_capped(tmp_path, monkeypatch):
    class Warned:
        def __init__(self, **kw):
            pass

        def convert_file(self, path):
            return ConversionResult(
                source=Path(path), success=True, markdown="x", kind="pdf",
                warning="OCR\nไม่พร้อม " * 100,
            )

    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(mcp_server, "Converter", Warned)
    _, payload = call({"files": [str(f)]})
    assert 0 < len(payload["warning"]) <= 300 and "\n" not in payload["warning"]


def test_library_print_does_not_reach_the_protocol_stream(tmp_path, monkeypatch):
    class Chatty:
        def __init__(self, **kw):
            pass

        def convert_file(self, path):
            print("LIBRARY NOISE")
            return ConversionResult(source=Path(path), success=True, markdown="ok", kind="text")

    f = tmp_path / "a.txt"
    f.write_text("x", encoding="utf-8")
    monkeypatch.setattr(mcp_server, "Converter", Chatty)
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "convert_file", "arguments": {"files": [str(f)]}}}
    stdin = types.SimpleNamespace(buffer=io.BytesIO(json.dumps(request).encode() + b"\n"))
    stdout = types.SimpleNamespace(buffer=io.BytesIO())
    stderr = io.StringIO()
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(sys, "stdout", stdout)
    monkeypatch.setattr(sys, "stderr", stderr)
    assert mcp_server.main() == 0
    written = stdout.buffer.getvalue().decode("utf-8")
    assert "NOISE" not in written
    assert json.loads(written)["result"]["isError"] is False
    assert "LIBRARY NOISE" in stderr.getvalue()


def test_main_without_streams_returns_nonzero(monkeypatch):
    monkeypatch.setattr(sys, "stdin", None)
    assert mcp_server.main() != 0


def test_child_process_speaks_json_only_and_exits_zero(tmp_path):
    f = tmp_path / "ไฟล์ทดสอบ.txt"
    f.write_text("ข้อความภาษาไทย", encoding="utf-8")
    messages = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call",
         "params": {"name": "convert_file", "arguments": {"files": [str(f)]}}},
    ]
    stdin = b"".join(json.dumps(m, ensure_ascii=False).encode("utf-8") + b"\n" for m in messages)
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "USERPROFILE": str(tmp_path), "HOME": str(tmp_path)}
    done = subprocess.run(
        [sys.executable, "-m", "doc2md", "mcp"], input=stdin, capture_output=True,
        timeout=120, cwd=ROOT, env=env,
    )
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    answers = [json.loads(line) for line in done.stdout.decode("utf-8").splitlines()]
    assert [a["id"] for a in answers] == [1, 2]
    assert "ข้อความภาษาไทย" in json.loads(answers[1]["result"]["content"][0]["text"])["markdown"]


def _fail_with(monkeypatch, tmp_path, name, error):
    f = tmp_path / name
    f.write_bytes(b"x")
    _Failing.error = error.replace("{p}", str(f))
    monkeypatch.setattr(mcp_server, "Converter", _Failing)
    return call({"files": [str(f)]})


def test_a_password_word_in_the_file_name_is_not_a_password_error(tmp_path, monkeypatch):
    _, payload = _fail_with(monkeypatch, tmp_path, "password-list.xlsx", "{p}: boom")
    assert payload["error"]["code"] == "internal"


def test_a_real_password_error_is_still_recognised_with_such_a_name(tmp_path, monkeypatch):
    _, payload = _fail_with(
        monkeypatch, tmp_path, "password-list.xlsx",
        "{p}: Password-protected file cannot be converted",
    )
    assert payload["error"]["code"] == "password-protected"


_NO_OCR = "ไฟล์นี้เป็นภาพหรือสแกน แต่เครื่องนี้ยังไม่มีตัวอ่านข้อความจากภาพ (Tesseract) จึงอ่านเนื้อหาไม่ได้"
_OCR_OFF = "ไฟล์นี้เป็นภาพหรือสแกน และ doc2md ปิดการอ่านข้อความจากภาพไว้ จึงอ่านเนื้อหาไม่ได้"
_OCR_EMPTY = "อ่านข้อความจากภาพแล้ว แต่ไม่พบข้อความที่อ่านได้"
_OTHER = "ข้อความที่ได้อาจไม่ครบหรือไม่ตรงกับเอกสาร ควรเปิดไฟล์จริงตรวจอีกครั้ง"


@pytest.mark.parametrize(
    "engine_text, thai",
    [
        ("OCR unavailable: tesseract missing at C:/secret/tesseract.exe", _NO_OCR),
        ("OCR disabled: No extractable text found on 2 page(s); OCR is switched off. C:/secret", _OCR_OFF),
        ("OCR completed but no readable text was found in the scanned PDF.", _OCR_EMPTY),
        ("OCR completed but no readable text was found in the image.", _OCR_EMPTY),
        ("OCR failed on all 3 page(s). C:/secret/a.pdf", _OTHER),
    ],
)
def test_warning_is_fixed_thai_by_category(tmp_path, monkeypatch, capsys, engine_text, thai):
    class Warned:
        def __init__(self, **kw):
            pass

        def convert_file(self, path):
            return ConversionResult(source=Path(path), success=True, markdown="x", kind="pdf", warning=engine_text)

    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1.4")
    monkeypatch.setattr(mcp_server, "Converter", Warned)
    _, payload = call({"files": [str(f)]})
    assert payload["warning"] == thai
    assert engine_text in capsys.readouterr().err


def test_exe_entry_never_opens_a_window_for_the_mcp_server(monkeypatch, capsys):
    sys.path.insert(0, str(ROOT))
    try:
        import doc2md_exe_entry
    finally:
        sys.path.remove(str(ROOT))
    opened = []
    fake = types.ModuleType("PyQt6.QtWidgets")
    fake.QApplication = lambda *a, **k: opened.append("app")
    fake.QMessageBox = types.SimpleNamespace(critical=lambda *a, **k: opened.append("box"))
    monkeypatch.setitem(sys.modules, "PyQt6", types.ModuleType("PyQt6"))
    monkeypatch.setitem(sys.modules, "PyQt6.QtWidgets", fake)
    with pytest.raises(SystemExit) as stop:
        doc2md_exe_entry.report_fatal(RuntimeError("start-up broke"), ["doc2md.exe", "mcp"])
    assert stop.value.code == 1
    assert opened == []
    assert "start-up broke" in capsys.readouterr().err


def test_child_process_reads_a_pdf_through_the_worker_process(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    pdf = tmp_path / "small.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "Hello doc2md worker")
    doc.save(str(pdf))
    doc.close()
    request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
               "params": {"name": "convert_file", "arguments": {"files": [str(pdf)]}}}
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "USERPROFILE": str(tmp_path), "HOME": str(tmp_path)}
    done = subprocess.run(
        [sys.executable, "-m", "doc2md", "mcp"], input=json.dumps(request).encode() + b"\n",
        capture_output=True, timeout=240, cwd=ROOT, env=env,
    )
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    answers = [json.loads(line) for line in done.stdout.decode("utf-8").splitlines()]
    assert len(answers) == 1 and answers[0]["result"]["isError"] is False
    payload = json.loads(answers[0]["result"]["content"][0]["text"])
    assert payload["kind"] == "pdf" and "Hello doc2md worker" in payload["markdown"]
