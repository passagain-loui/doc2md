"""`doc2md mcp`: a minimal MCP server over stdio with one read tool, convert_file.

JSON-RPC 2.0, one JSON object per line, UTF-8. stdout carries protocol lines
only; everything else goes to stderr. Nothing is written to disk, no network,
no window, and OCR is never installed (Tesseract is used only when present).
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
from pathlib import Path

from doc2md import __version__
from doc2md.core.config import load_config
from doc2md.core.converter import Converter

MAX_MARKDOWN_CHARS = 500_000
CALL_DEADLINE_S = 300.0
PROTOCOL_VERSION = "2025-06-18"

_MSG_ONE_FILE = "ต้องระบุไฟล์หนึ่งไฟล์"
_MSG_NOT_FOUND = "ไม่พบไฟล์นี้"
_MSG_UNSUPPORTED = "doc2md อ่านไฟล์ชนิดนี้ไม่ได้"
_MSG_PASSWORD = "ไฟล์นี้ตั้งรหัสผ่านไว้"
_MSG_TIMEOUT = "ใช้เวลาแปลงนานเกิน 5 นาที จึงหยุด"
_MSG_INTERNAL = "แปลงไฟล์ไม่สำเร็จ"

_PASSWORD = re.compile(r"password|encrypt", re.I)

_WARN_NO_OCR = "ไฟล์นี้เป็นภาพหรือสแกน แต่เครื่องนี้ยังไม่มีตัวอ่านข้อความจากภาพ (Tesseract) จึงอ่านเนื้อหาไม่ได้"
_WARN_OCR_OFF = "ไฟล์นี้เป็นภาพหรือสแกน และ doc2md ปิดการอ่านข้อความจากภาพไว้ จึงอ่านเนื้อหาไม่ได้"
_WARN_OCR_EMPTY = "อ่านข้อความจากภาพแล้ว แต่ไม่พบข้อความที่อ่านได้"
_WARN_OTHER = "ข้อความที่ได้อาจไม่ครบหรือไม่ตรงกับเอกสาร ควรเปิดไฟล์จริงตรวจอีกครั้ง"


def _thai_warning(engine_text: str) -> str:
    """Fixed Thai text by category; the engine's own words can hold a path."""
    if engine_text.startswith("OCR unavailable"):
        return _WARN_NO_OCR
    if engine_text.startswith("OCR disabled"):
        return _WARN_OCR_OFF
    if engine_text.startswith("OCR completed but no readable text"):
        return _WARN_OCR_EMPTY
    return _WARN_OTHER

_TOOL = {
    "name": "convert_file",
    "description": "Convert one document (PDF, Word, Excel, PowerPoint, HTML, e-mail, image, text) to Markdown.",
    "inputSchema": {
        "type": "object",
        "properties": {
            "files": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "maxItems": 1,
                "description": "Exactly one absolute path.",
            }
        },
        "required": ["files"],
        "additionalProperties": False,
    },
}


def _error(code: str, message: str) -> tuple[bool, dict]:
    return True, {"error": {"code": code, "message": message}}


def _cut(markdown: str) -> str:
    """At most MAX_MARKDOWN_CHARS, ending at a line end when there is one."""
    if len(markdown) <= MAX_MARKDOWN_CHARS:
        return markdown
    end = markdown.rfind("\n", 0, MAX_MARKDOWN_CHARS + 1)
    return markdown[:end] if end > 0 else markdown[:MAX_MARKDOWN_CHARS]


def convert_tool(arguments: dict) -> tuple[bool, dict]:
    files = arguments.get("files") if isinstance(arguments, dict) else None
    if not (isinstance(files, list) and len(files) == 1 and isinstance(files[0], str) and files[0]):
        return _error("invalid-argument", _MSG_ONE_FILE)
    source = files[0]
    path = Path(source)
    try:
        found = path.is_file()
    except (OSError, ValueError):  # a name no file can have
        found = False
    if not found:
        return _error("file-not-found", _MSG_NOT_FOUND)

    cfg = load_config(search_paths=(Path.home(),))
    cancel = threading.Event()
    converter = Converter(
        # The deadline below is the real limit, so the per-file timeout must not undercut it.
        timeout=max(float(cfg["timeout"]), CALL_DEADLINE_S),
        options={
            "max_rows": int(cfg["max_rows"]),
            "pdf_ocr_fallback": bool(cfg["ocr_enabled"]),
            "pdf_tables": bool(cfg["pdf_tables"]),
            "ocr_lang": cfg["ocr_lang"],
            "include_hidden_sheets": False,
        },
        cancel_event=cancel,
    )
    timer = threading.Timer(CALL_DEADLINE_S, cancel.set)
    timer.daemon = True
    timer.start()
    try:
        result = converter.convert_file(path)
    except Exception as exc:  # the converter reports failures itself; this is the last net
        print(f"convert_file: {type(exc).__name__}: {exc}", file=sys.stderr)
        return _error("internal", _MSG_INTERNAL)
    finally:
        timer.cancel()

    if not result.success:
        raw = result.error or ""
        print(f"convert_file failed: {raw}", file=sys.stderr)
        if cancel.is_set():
            return _error("timeout", _MSG_TIMEOUT)
        if result.kind in ("unknown", "media") or "No engine registered" in raw:
            return _error("unsupported-type", _MSG_UNSUPPORTED)
        # The raw text starts with the path; a file named password-list.xlsx must not match.
        words = raw.replace(str(path), "").replace(source, "").replace(path.name, "")
        if _PASSWORD.search(words):
            return _error("password-protected", _MSG_PASSWORD)
        return _error("internal", _MSG_INTERNAL)

    markdown = result.markdown
    payload = {
        "source": source,
        "kind": result.kind,
        "markdown": _cut(markdown),
        "chars": len(markdown),
        "truncated": len(markdown) > MAX_MARKDOWN_CHARS,
    }
    if result.warning:
        print(f"convert_file warning: {result.warning}", file=sys.stderr)
        payload["warning"] = _thai_warning(result.warning)
    return False, payload


def _reply(request_id, **body) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, **body}


def handle(message: dict) -> dict | None:
    if "id" not in message:
        return None  # a notification never gets an answer
    request_id, method = message["id"], message.get("method")
    params = message.get("params")
    params = params if isinstance(params, dict) else {}
    if method == "initialize":
        return _reply(request_id, result={
            "protocolVersion": PROTOCOL_VERSION,
            "serverInfo": {"name": "doc2md", "version": __version__},
            "capabilities": {"tools": {}},
        })
    if method == "ping":
        return _reply(request_id, result={})
    if method == "tools/list":
        return _reply(request_id, result={"tools": [_TOOL]})
    if method == "tools/call":
        name = params.get("name")
        if name != _TOOL["name"]:
            return _reply(request_id, error={"code": -32602, "message": f"Unknown tool: {name}"})
        is_error, payload = convert_tool(params.get("arguments"))
        text = json.dumps(payload, ensure_ascii=False)
        return _reply(request_id, result={"content": [{"type": "text", "text": text}], "isError": is_error})
    return _reply(request_id, error={"code": -32601, "message": f"Method not found: {method}"})


def serve(reader, writer) -> None:
    """Answer one JSON line per request until the reader ends."""
    for line in reader:
        try:
            message = json.loads(line.decode("utf-8", "replace"))
        except (ValueError, RecursionError):
            continue
        if not isinstance(message, dict):
            continue
        try:
            answer = handle(message)
            data = None if answer is None else json.dumps(answer, ensure_ascii=False).encode("utf-8")
        except Exception as exc:  # one bad request must not end the server
            print(f"mcp: {type(exc).__name__}: {exc}", file=sys.stderr)
            if "id" not in message:
                continue
            error = _reply(message["id"], error={"code": -32603, "message": "Internal error"})
            data = json.dumps(error).encode("utf-8")
        if data is not None:
            try:
                writer.write(data + b"\n")
                writer.flush()
            except (OSError, ValueError):
                return  # the client is gone


def _protocol_stream(stdout):
    """A private copy of *stdout* for the protocol lines.

    Descriptor 1 itself then points at stderr, so neither a C library nor a
    worker process, which inherits it, can write into the protocol.
    """
    try:
        number = stdout.fileno()
    except (AttributeError, OSError, ValueError):
        return getattr(stdout, "buffer", None)
    private = os.fdopen(os.dup(number), "wb")
    try:
        os.dup2(2, number)
    except OSError:  # no stderr
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, number)
        os.close(null)
    if sys.platform == "win32":
        import ctypes
        import msvcrt

        # What a child process gets; a windowed build does not keep it in step.
        ctypes.windll.kernel32.SetStdHandle(-11, ctypes.c_void_p(msvcrt.get_osfhandle(number)))
    return private


def main() -> int:
    # Windowed frozen builds have no stdin/stdout when nothing is piped.
    if sys.stdin is None or sys.stdout is None:
        return 1
    reader = getattr(sys.stdin, "buffer", None)
    writer = _protocol_stream(sys.stdout)
    if reader is None or writer is None:
        return 1
    # A stray print() must never reach the protocol stream.
    sys.stdout = sys.stderr if sys.stderr is not None else open(os.devnull, "w", encoding="utf-8")
    serve(reader, writer)
    return 0
