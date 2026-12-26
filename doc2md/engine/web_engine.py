"""Web engine: HTML pages and RFC-822 email (.eml) to Markdown."""

from __future__ import annotations

import email
import re
from email import policy
from pathlib import Path

from doc2md.core.errors import ConversionError, EngineUnavailableError
from doc2md.core.encoding import decode_bytes
from doc2md.core.router import FileKind
from doc2md.engine.base import BaseEngine, fence_for

_ALLOWED_HEADINGS = {f"h{i}" for i in range(1, 7)}
_DROP_TAGS = {"script", "style", "noscript", "template", "iframe", "svg", "nav", "select", "datalist"}
# Tags that stand on lines of their own. Any other tag is part of its sentence.
_BLOCK_TAGS = _ALLOWED_HEADINGS | {
    "address", "article", "aside", "blockquote", "body", "center", "dd", "details", "div", "dl", "dt",
    "fieldset", "figcaption", "figure", "footer", "form", "header", "hr", "html", "li", "main", "ol",
    "p", "pre", "section", "summary", "table", "tbody", "td", "tfoot", "th", "thead", "tr", "ul",
}


class _Block(str):
    """Rendered Markdown that stands on its own lines (a plain ``str`` is part of a sentence)."""


class _List(_Block):
    """A list: inside a list item it follows the item's text with no blank line."""


class WebEngine(BaseEngine):
    name = "web"
    supported_kinds = (FileKind.HTML, FileKind.EML)
    requires_process_isolation = False

    def convert(self, source: Path, options: dict) -> str:
        self.validate_source(source)
        try:
            if source.suffix.lower() == ".eml" or _looks_like_eml(source):
                return self._convert_eml(source, options)
            return self._convert_html(source, options)
        except RecursionError as exc:
            raise ConversionError(f"HTML is nested too deeply to convert: {source}") from exc

    def _convert_html(self, source: Path, options: dict) -> str:
        soup = self._soup(decode_bytes(source.read_bytes()))
        title_tag = soup.find("title")
        title = title_tag.get_text(strip=True) if title_tag is not None else ""
        parts = [f"# {title or Path(source).stem}", ""]
        parts.append(self._render_children(soup.body or soup))
        return "\n".join(parts).strip() + "\n"

    @staticmethod
    def _soup(html: str):
        """*html* parsed, without the tags that hold no content."""
        try:
            from bs4 import BeautifulSoup
        except ImportError as exc:
            raise EngineUnavailableError(
                "HTML backend missing: pip install 'doc2md[docs]' (beautifulsoup4)"
            ) from exc

        html = html.replace("\r\n", "\n")
        try:
            soup = BeautifulSoup(html, "lxml")
        except RecursionError:
            raise
        except Exception:
            soup = BeautifulSoup(html, "html.parser")
        for tag in soup(_DROP_TAGS):
            tag.decompose()
        return soup

    def _render_children(self, node) -> str:
        return self._join(self._collect_children(node))

    def _render_node(self, node) -> str:
        return self._join(self._collect(node))

    def _collect_children(self, node) -> list[str]:
        return [piece for child in node.children for piece in self._collect(child)]

    @staticmethod
    def _join(pieces: list[str], tight_lists: bool = False) -> str:
        """Pieces of a sentence joined as they come, blocks set apart by a blank line."""
        out = ""
        inline: list[str] = []

        def add(text: str, separator: str) -> None:
            nonlocal out
            if text:
                out += (separator if out else "") + text

        def flush() -> None:
            text = re.sub(r" {2,}", " ", "".join(inline)).strip()
            inline.clear()
            add(re.sub(r" *\n *", "  \n", text), "\n\n")

        for piece in pieces:
            if isinstance(piece, _Block):
                flush()
                add(piece, "\n" if tight_lists and isinstance(piece, _List) else "\n\n")
            else:
                inline.append(piece)
        flush()
        return out

    def _collect(self, node) -> list[str]:
        """*node* as Markdown pieces: ``_Block`` for blocks, plain strings inside a sentence."""
        from bs4 import CData, Comment, Declaration, Doctype, NavigableString, ProcessingInstruction, Tag

        if isinstance(node, (Comment, Doctype, Declaration, ProcessingInstruction, CData)):
            return []
        if isinstance(node, NavigableString):
            return [re.sub(r"\s+", " ", str(node))]
        if not isinstance(node, Tag):
            return []
        name = node.name.lower()

        if name in _ALLOWED_HEADINGS:
            text = node.get_text(" ", strip=True)
            return [_Block(f"{'#' * int(name[1])} {text}")] if text else []
        if name == "br":
            return ["\n"]
        if name == "hr":
            return [_Block("---")]
        if name in ("ul", "ol"):
            return [_List(self._render_list(node))]
        if name == "table":
            return [_Block(self._render_table(node))]
        if name == "pre":
            text = node.get_text().rstrip()
            fence = fence_for(text)
            return [_Block(f"{fence}\n{text}\n{fence}")]
        if name == "img":
            src = node.get("src") or ""
            return [f"![{node.get('alt') or ''}]({src})"] if src else []
        if name == "code":
            text = " ".join(node.get_text().split())
            if "`" in text:
                return [f"`` {text} ``"]
            return [f"`{text}`"] if text else []

        pieces = self._collect_children(node)
        if name == "blockquote":
            return [_Block("\n".join(f"> {line}".rstrip() for line in self._join(pieces).splitlines()))]
        if name in _BLOCK_TAGS:
            return [_Block(self._join(pieces))]
        if name == "a":
            return self._link(node, pieces)
        if name in ("strong", "b"):
            return self._wrap(pieces, "**", "**")
        if name in ("em", "i"):
            return self._wrap(pieces, "*", "*")
        return pieces  # span, font, unknown tags: their content, in place

    def _link(self, node, pieces: list[str]) -> list[str]:
        href = node.get("href") or ""
        if not href:
            return pieces
        if any(isinstance(piece, _Block) for piece in pieces):
            pieces = [node.get_text(" ", strip=True)]
        return self._wrap(pieces, "[", f"]({href})") if "".join(pieces).strip() else [f"[{href}]({href})"]

    @staticmethod
    def _wrap(pieces: list[str], opening: str, closing: str) -> list[str]:
        """Markers around inline *pieces*, with the spaces at the edges left outside."""
        text = "".join(pieces)
        body = text.strip()
        if not body or any(isinstance(piece, _Block) for piece in pieces):
            return pieces
        lead = text[: len(text) - len(text.lstrip())]
        return [lead, f"{opening}{body}{closing}", text[len(text.rstrip()):]]

    def _render_list(self, node) -> str:
        from bs4 import Tag

        lines: list[str] = []
        ordered = node.name.lower() == "ol"
        number = 0
        indent = "  "
        for child in node.children:
            nested = isinstance(child, Tag) and child.name.lower() in ("ul", "ol")
            pieces = self._collect_children(child) if isinstance(child, Tag) and not nested else self._collect(child)
            text = self._join(pieces, tight_lists=True)
            if not text:
                continue
            body = text.split("\n")
            if not nested or not lines:  # a list placed directly in a list belongs to the item before it
                number += 1
                marker = f"{number}." if ordered else "-"
                indent = " " * (len(marker) + 1)
                lines.append(f"{marker} {body.pop(0)}")
            lines.extend(f"{indent}{line}" if line else "" for line in body)
        return "\n".join(lines)

    def _render_table(self, table) -> str:
        # Rows of this table only: a nested table is part of the cell that holds it.
        rows = [tr for tr in table.find_all("tr") if tr.find_parent("table") is table]
        grid = []
        for tr in rows:
            cells = [" ".join(c.get_text(" ", strip=True).split()).replace("|", "\\|")
                     for c in tr.find_all(["th", "td"], recursive=False)]
            if any(cells):
                grid.append(cells)
        if not grid:
            return ""
        width = max(len(r) for r in grid)
        grid = [r + [""] * (width - len(r)) for r in grid]
        lines = [
            "| " + " | ".join(grid[0]) + " |",
            "| " + " | ".join(["---"] * width) + " |",
        ]
        lines.extend("| " + " | ".join(r) + " |" for r in grid[1:])
        return "\n".join(lines)

    def _convert_eml(self, source: Path, options: dict) -> str:
        raw = source.read_bytes()
        try:
            message = email.message_from_bytes(raw, policy=policy.default)
        except Exception as exc:
            raise ConversionError(f"Unreadable EML file: {source} ({exc})") from exc

        subject = self._header(message, "Subject")
        sender = self._header(message, "From")
        to = self._header(message, "To")
        date = self._header(message, "Date")

        parts = [f"# {subject or Path(source).name}", ""]
        meta = [f"- **From:** {sender}"]
        if to:
            meta.append(f"- **To:** {to}")
        if date:
            meta.append(f"- **Date:** {date}")
        parts.extend(meta)
        parts.append("")

        body_text, attachments = self._extract_body(message)
        parts.append(body_text.strip())
        if attachments:
            parts.append("")
            parts.append("## Attachments")
            for name in attachments:
                parts.append(f"- {name}")
        return "\n".join(parts).strip() + "\n"

    @staticmethod
    def _header(message, key: str) -> str:
        try:
            value = message.get(key, "")
            return str(value) if value else ""
        except Exception:
            return ""

    def _extract_body(self, message):
        attachments: list[str] = []
        texts = self._part_texts(message, attachments)
        return "\n\n".join(texts) or "_(no textual body found)_", attachments

    def _part_texts(self, part, attachments: list[str]) -> list[str]:
        """The readable texts of *part* in order; attachment names go to *attachments*."""
        content_type = part.get_content_type()
        if part.is_multipart():
            children = part.get_payload()
            texts = [self._part_texts(child, attachments) for child in children]
            if content_type != "multipart/alternative":
                return [text for found in texts for text in found]
            # The same content several times over: the plain version if it has one.
            plain = [
                found for child, found in zip(children, texts) if child.get_content_type() == "text/plain"
            ]
            return next((found for found in plain + texts if found), [])
        filename = part.get_filename()
        if filename or str(part.get_content_disposition() or "") == "attachment":
            attachments.append(filename or f"attachment ({content_type})")
            return []
        text = ""
        if content_type == "text/plain":
            text = self._decode_part(part)
        elif content_type == "text/html":
            text = self._html_to_text(self._decode_part(part))
        return [text.strip()] if text.strip() else []

    def _decode_part(self, part) -> str:
        try:
            payload = part.get_content()
            if isinstance(payload, bytes):
                return decode_bytes(payload)
            return str(payload)
        except LookupError:
            raw = part.get_payload(decode=True) or b""
            return decode_bytes(raw)
        except Exception:
            raw = part.get_payload(decode=True) or b""
            return decode_bytes(raw)

    @classmethod
    def _html_to_text(cls, html: str) -> str:
        try:
            soup = cls._soup(html)
        except EngineUnavailableError:
            return re.sub(r"<[^>]+>", "", html)
        return cls()._render_children(soup.body or soup)


def _looks_like_eml(source: Path) -> bool:
    try:
        with open(source, "rb") as fh:
            head = fh.read(2048)
    except OSError:
        return False
    try:
        text = head.decode("utf-8", errors="ignore")
    except Exception:
        return False
    hits = sum(
        1
        for line in text.splitlines()[:20]
        if re.match(r"(?i)^(from|to|subject|date|message-id|mime-version):", line.strip())
    )
    return hits >= 2
