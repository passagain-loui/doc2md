"""Routing, chunking, configuration, bridge, MCP and command-line edge cases."""

from __future__ import annotations

import http.server
import io
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest
from typer.testing import CliRunner

from doc2md import mcp_server
from doc2md.cli import main as cli_main
from doc2md.core import cleaner, contextmenu, exporter
from doc2md.core.bridge import BridgeDocument, BridgeError, BridgePayload, FileDropTransport, HttpTransport
from doc2md.core.chunker import chunk_markdown
from doc2md.core.config import DEFAULTS, load_config
from doc2md.core.router import FileKind, detect
from doc2md.core.tokens import estimate_tokens

ROOT = Path(__file__).resolve().parents[1]
runner = CliRunner()


def _doc(name="a", markdown="# A\n"):
    return BridgeDocument(name=name, markdown=markdown, source=f"{name}.txt", engine="t", kind="text")


# ------------------------------------------------------------------- router


@pytest.mark.parametrize("name, text", [("bmi.csv", "BMI,Age,Weight\n21,30,60\n"), ("car.txt", "BMW 320i, 2019, white")])
def test_text_that_starts_with_bm_is_not_a_bitmap(tmp_path, name, text):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    assert detect(path).kind in (FileKind.CSV, FileKind.TEXT)


def test_a_real_bitmap_is_found_by_content(tmp_path):
    from PIL import Image

    path = tmp_path / "picture.bin"
    Image.new("RGB", (4, 4), "red").save(path, format="BMP")
    assert detect(path).mime == "image/bmp"


@pytest.mark.parametrize("name, text, kind", [
    ("tool.py", 'PAGE = "<html><body></body></html>"\n', FileKind.CODE),
    ("guide.md", "# Guide\n\nStart the page with `<html>`.\n", FileKind.TEXT),
    ("notes.txt", "Meeting notes\nFrom: 10:00\nTo: 11:00\n", FileKind.TEXT),
    ("saved.txt", "<!DOCTYPE html><html><body>hi</body></html>", FileKind.HTML),
    ("mail.txt", "From: a@b.c\nTo: x@y.z\nSubject: hi\n\nbody\n", FileKind.EML),
])
def test_a_known_extension_is_not_overruled_by_a_mention(tmp_path, name, text, kind):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    assert detect(path).kind == kind


# ------------------------------------------------------------------ chunker


def test_thai_without_spaces_stays_within_the_budget():
    text = "การประชุมคณะกรรมการบริหารครั้งที่หนึ่ง" * 12
    chunks = chunk_markdown(text, 50)
    assert max(estimate_tokens(chunk) for chunk in chunks) <= 50
    assert "".join(chunks).replace(" ", "") == text
    assert not any(chunk[0] in "ัิีึืฺุู็่้๊๋์ํ๎" for chunk in chunks)


def test_a_long_tilde_fence_is_closed_in_every_chunk():
    body = "\n".join(f"line {n} = value {n}" for n in range(80))
    chunks = chunk_markdown(f"~~~python\n{body}\n~~~", 60)
    assert len(chunks) > 1
    for chunk in chunks:
        assert chunk.startswith("~~~python\n") and chunk.endswith("\n~~~")


def test_a_fence_shown_inside_a_longer_fence_does_not_end_it():
    text = "````md\n```py\nx = 1\n```\nstill inside\n````\n\nafter"
    assert cleaner.split_blocks(text)[0] == (cleaner.CODE, text.rsplit("\n\n", 1)[0])
    assert chunk_markdown(text, 1000)[0].count("still inside") == 1


def test_a_heading_counts_towards_the_first_chunk():
    text = "# " + "A long heading about the budget " * 2 + "\n\n" + "word " * 400
    assert max(estimate_tokens(chunk) for chunk in chunk_markdown(text, 60)) <= 60


# ------------------------------------------------------------------ cleaner


def test_blank_lines_inside_code_are_kept():
    code = "```python\nimport os\n\n\ndef f():\n    pass\n```"
    assert cleaner.optimize(f"text\n\n\n\n{code}\n\n\n\nmore") == f"text\n\n{code}\n\nmore\n"


def test_format_text_in_inline_code_is_kept():
    text = "Use `{value:.2f}` and ``{a: b}``, not {color: red} here.\n"
    cleaned = cleaner.optimize(text)
    assert "`{value:.2f}`" in cleaned and "``{a: b}``" in cleaned
    assert "color" not in cleaned


# ------------------------------------------------------------------- config


@pytest.mark.parametrize("raw", [
    "stats = true\n".encode("utf-16"), b"stats = \xff\xfe\xfa\n",
])
def test_an_unreadable_config_falls_back_and_says_so(tmp_path, raw):
    (tmp_path / "doc2md.toml").write_bytes(raw)
    told = []
    assert load_config([tmp_path], on_error=told.append) == DEFAULTS
    assert told


def test_a_config_saved_with_a_bom_is_read(tmp_path):
    (tmp_path / "doc2md.toml").write_bytes(b"\xef\xbb\xbfstats = true\n")
    assert load_config([tmp_path])["stats"] is True


def test_values_of_the_wrong_kind_keep_the_default(tmp_path):
    (tmp_path / "doc2md.toml").write_text(
        'ocr_enabled = "false"\nmax_rows = false\ntimeout = true\nchunk = 0\n', encoding="utf-8")
    assert load_config([tmp_path]) == DEFAULTS
    (tmp_path / "doc2md.toml").write_text("timeout = inf\nmax_rows = 0\n", encoding="utf-8")
    assert load_config([tmp_path]) == DEFAULTS


# ------------------------------------------------------------------- bridge


def test_no_empty_bundle_folder_is_left(tmp_path):
    with pytest.raises(BridgeError):
        FileDropTransport(tmp_path / "in").send(BridgePayload())
    assert not list(tmp_path.glob("in/*"))


def test_a_failed_bundle_is_removed(tmp_path, monkeypatch):
    def full(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("doc2md.core.bridge.atomic_write_text", full)
    with pytest.raises(BridgeError, match="disk full"):
        FileDropTransport(tmp_path / "in").send(BridgePayload(documents=[_doc()]))
    assert not list(tmp_path.glob("in/*"))


@pytest.fixture
def redirecting_server():
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append(("POST", self.path))
            self.rfile.read(int(self.headers["Content-Length"]))
            self.send_response(302)
            self.send_header("Location", f"http://localhost:{self.server.server_port}/elsewhere")
            self.end_headers()

        def do_GET(self):
            seen.append(("GET", self.headers.get("Authorization")))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_port, seen
    server.shutdown()
    server.server_close()


def test_a_redirect_is_an_error_and_never_carries_the_token(redirecting_server):
    port, seen = redirecting_server
    with pytest.raises(BridgeError, match="302"):
        HttpTransport(f"http://127.0.0.1:{port}/in", token="t0ken").send(BridgePayload(documents=[_doc()]))
    assert seen == [("POST", "/in")]


def test_a_malformed_endpoint_is_a_bridge_error():
    with pytest.raises(BridgeError):
        HttpTransport("http://127.0.0.1:notaport/x").send(BridgePayload(documents=[_doc()]))


def test_bridge_command_reports_a_bad_endpoint_before_converting(tmp_path, monkeypatch):
    source = tmp_path / "a.txt"
    source.write_text("hello", encoding="utf-8")
    monkeypatch.setattr(cli_main.Converter, "convert_file", lambda *a, **k: pytest.fail("converted first"))
    result = runner.invoke(cli_main.app, ["bridge", str(source), "-i", str(tmp_path / "in"), "--endpoint", "ftp://x"])
    assert result.exit_code == 1
    assert "Bridge failed" in result.output


# ---------------------------------------------------------------------- mcp


def _serve(*messages) -> list[dict]:
    out = io.BytesIO()
    mcp_server.serve(io.BytesIO(b"".join(json.dumps(m).encode() + b"\n" for m in messages)), out)
    return [json.loads(line) for line in out.getvalue().splitlines()]


def test_an_unexpected_error_answers_and_the_server_goes_on(monkeypatch):
    real = mcp_server.handle

    def handle(message):
        if message["method"] == "boom":
            raise RuntimeError("C:/secret/path")
        return real(message)

    monkeypatch.setattr(mcp_server, "handle", handle)
    first, second = _serve({"id": 1, "method": "boom"}, {"id": 2, "method": "ping"})
    assert first["id"] == 1 and first["error"]["code"] == -32603
    assert "secret" not in json.dumps(first)
    assert second == {"jsonrpc": "2.0", "id": 2, "result": {}}


def test_a_reader_that_went_away_ends_the_server_quietly():
    class Gone:
        def write(self, data):
            raise BrokenPipeError

        def flush(self):
            pass

    mcp_server.serve(io.BytesIO(b'{"id": 1, "method": "ping"}\n'), Gone())


def test_a_path_with_a_null_byte_is_simply_not_found(monkeypatch):
    def old_python(self):  # what Path.is_file did before Python 3.14
        raise ValueError("embedded null character")

    monkeypatch.setattr(Path, "is_file", old_python)
    is_error, payload = mcp_server.convert_tool({"files": ["a\x00b"]})
    assert is_error and payload["error"]["code"] == "file-not-found"


def test_only_protocol_lines_reach_stdout():
    code = (
        "import os, subprocess, sys\n"
        "from doc2md import mcp_server as m\n"
        "def handle(message):\n"
        "    os.write(1, b'raw noise\\n')\n"
        "    subprocess.run([sys.executable, '-c', 'print(\"child noise\")'])\n"
        "    return {'id': message['id']}\n"
        "m.handle = handle\n"
        "sys.exit(m.main())\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code], input=b'{"id": 1, "method": "x"}\n', capture_output=True, timeout=60, cwd=ROOT)
    assert done.returncode == 0, done.stderr
    assert done.stdout == b'{"id": 1}\n'
    assert b"raw noise" in done.stderr and b"child noise" in done.stderr


# ---------------------------------------------------------------------- cli


def test_a_wildcard_in_a_folder_name_works_with_a_full_path(tmp_path):
    for folder in ("one", "two"):
        (tmp_path / folder / "deep").mkdir(parents=True)
        (tmp_path / folder / "deep" / "a.txt").write_text("x", encoding="utf-8")
    assert len(cli_main._expand_targets([tmp_path / "*" / "deep" / "*.txt"])) == 2
    assert len(cli_main._expand_targets([tmp_path / "**" / "*.txt"])) == 2


def test_stdout_carries_only_the_markdown(tmp_path):
    source = tmp_path / "a.txt"
    source.write_text("hello there", encoding="utf-8")
    for extra in ([], ["--quiet"], ["--stats"]):
        done = subprocess.run(
            [sys.executable, "-m", "doc2md", "convert", str(source), "--stdout", *extra],
            capture_output=True, timeout=60, cwd=ROOT, env={**os.environ, "USERPROFILE": str(tmp_path)})
        assert done.returncode == 0, done.stderr
        assert done.stdout.decode("utf-8").split() == ["#", "a.txt", "```text", "hello", "there", "```"], extra
        assert done.stderr


def test_a_chunk_never_replaces_another_document_of_the_run(tmp_path):
    first = tmp_path / "one" / "report.part001.txt"
    second = tmp_path / "two" / "report.txt"
    for path, text in ((first, "the first document"), (second, "the second document")):
        path.parent.mkdir()
        path.write_text(text, encoding="utf-8")
    out = tmp_path / "out"
    result = runner.invoke(cli_main.app, ["convert", str(first), str(second), "-o", str(out), "--chunk", "500"])
    assert result.exit_code == 0, result.output
    assert "the first document" in (out / "report.part001.md").read_text(encoding="utf-8")
    assert any("the second document" in p.read_text(encoding="utf-8") for p in out.glob("report.part001-*.md"))


@pytest.mark.parametrize("args, expected", [([], None), (["--timeout", "5"], 5.0), (["--timeout", "60"], 60.0)])
def test_only_a_given_timeout_is_passed_on(tmp_path, monkeypatch, args, expected):
    source = tmp_path / "a.txt"
    source.write_text("x", encoding="utf-8")
    seen = []
    real = cli_main.Converter

    def spy(*a, **k):
        seen.append(k["timeout"])
        return real(*a, **k)

    monkeypatch.setattr(cli_main, "Converter", spy)
    monkeypatch.setattr(cli_main, "load_config", lambda on_error=None: dict(DEFAULTS))
    assert runner.invoke(cli_main.app, ["convert", str(source), "--stdout", *args]).exit_code == 0
    assert runner.invoke(cli_main.app, ["bridge", str(source), "-i", str(tmp_path / "in"), *args]).exit_code == 0
    assert seen == [expected, expected]


# ------------------------------------------------------- exporter, menu entry


def test_word_export_keeps_nesting_bold_and_code(tmp_path):
    from docx import Document

    text = "Plain **bold** end\n\n- top\n  - nested\n  continued text\n\n```\n- not a bullet **x**\n```\n"
    ok, message = exporter.export_markdown(text, tmp_path / "x.docx", "docx")
    assert ok, message
    paragraphs = {p.text: p for p in Document(str(tmp_path / "x.docx")).paragraphs}
    assert [(r.text, bool(r.bold)) for r in paragraphs["Plain bold end"].runs] == [
        ("Plain ", False), ("bold", True), (" end", False)]
    assert paragraphs["nested"].style.name == "List Bullet 2"
    assert paragraphs["continued text"].style.name == "Normal"
    assert paragraphs["- not a bullet **x**"].style.name == "Normal"
    assert not any("```" in text for text in paragraphs)


def test_publishing_works_where_hard_links_do_not(tmp_path, monkeypatch):
    import errno

    def no_links(src, dst):
        raise OSError(errno.EPERM, "Operation not permitted")

    monkeypatch.setattr(exporter.os, "name", "posix")
    monkeypatch.setattr(exporter.os, "link", no_links, raising=False)
    tmp = tmp_path / "x.tmp"
    tmp.write_text("new", encoding="utf-8")
    target = str(tmp_path / "x.md")
    exporter._publish_new(str(tmp), target)
    assert open(target, encoding="utf-8").read() == "new" and not os.path.exists(tmp)
    tmp2 = str(tmp_path / "y.tmp")
    open(tmp2, "w").close()
    with pytest.raises(FileExistsError):
        exporter._publish_new(tmp2, target)
    assert open(target, encoding="utf-8").read() == "new"


@pytest.mark.skipif(sys.platform != "win32", reason="registry")
def test_a_refused_registry_change_is_reported(monkeypatch):
    import winreg

    def refused(*args, **kwargs):
        raise PermissionError(5, "Access is denied")

    monkeypatch.setattr(winreg, "CreateKey", refused)
    with pytest.raises(contextmenu.ContextMenuError, match="denied"):
        contextmenu.install()
    monkeypatch.setattr(winreg, "OpenKey", refused)
    with pytest.raises(contextmenu.ContextMenuError, match="denied"):
        contextmenu.uninstall()
