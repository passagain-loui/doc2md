"""Text that Office files hold must reach the Markdown: links, signs, merges, emoji."""

import re
import struct
import zipfile

import pytest

from doc2md.core.converter import Converter
from doc2md.core.errors import ConversionError
from doc2md.engine import base
from doc2md.engine.doc_engine import DocEngine, _Para, _parse_sprms, render_paragraphs
from doc2md.engine.docx_engine import DocxEngine
from doc2md.engine.excel_engine import ExcelEngine, format_cell_value, sheet_xml_paths
from doc2md.engine.ppt_engine import PptEngine, _walk
from doc2md.engine.pptx_engine import PptxEngine
from doc2md.engine.rtf import rtf_to_text
from tests.legacy_builders import BOLD, build_cfb, build_doc, build_ppt

docx = pytest.importorskip("docx")
openpyxl = pytest.importorskip("openpyxl")


def _write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    return path


# ------------------------------------------------------------------- .docx


def _element(tag, *children, text=None, **attrs):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    node = OxmlElement(tag)
    for key, value in attrs.items():
        node.set(qn(key.replace("_", ":")), value)
    if text is not None:
        node.text = text
    for child in children:
        node.append(child)
    return node


def _run(text):
    return _element("w:r", _element("w:t", text=text))


def _docx(tmp_path, document):
    path = tmp_path / "d.docx"
    document.save(path)
    return DocxEngine().convert(path, {})


@pytest.mark.parametrize("wrapper", ["w:hyperlink", "w:ins", "w:smartTag"])
def test_docx_text_inside_an_inline_wrapper_is_kept(tmp_path, wrapper):
    document = docx.Document()
    paragraph = document.add_paragraph("Contact ")
    paragraph._p.append(_element(wrapper, _run("a@example.com")))
    paragraph.add_run(" for help")

    assert "Contact a@example.com for help" in _docx(tmp_path, document)


def test_docx_link_in_a_heading_and_control_in_a_cell_are_kept(tmp_path):
    document = docx.Document()
    document.add_heading("See ", level=1)._p.append(_element("w:ins", _run("Annex")))
    cell = document.add_table(rows=1, cols=1).cell(0, 0)
    cell.paragraphs[0]._p.append(_element("w:sdt", _element("w:sdtContent", _run("filled in"))))

    output = _docx(tmp_path, document)
    assert "# See Annex" in output
    assert "filled in" in output


def test_docx_moved_away_text_is_not_repeated(tmp_path):
    document = docx.Document()
    paragraph = document.add_paragraph("kept")
    paragraph._p.append(_element("w:moveFrom", _run("OLD PLACE")))

    assert "OLD PLACE" not in _docx(tmp_path, document)


def test_docx_block_content_control_is_kept(tmp_path):
    document = docx.Document()
    inner = document.add_paragraph("Cover title")._p
    document.element.body.insert(0, _element("w:sdt", _element("w:sdtContent", inner)))

    assert "Cover title" in _docx(tmp_path, document)


def test_docx_only_the_title_style_is_a_title(tmp_path):
    from docx.enum.style import WD_STYLE_TYPE

    document = docx.Document()
    document.styles.add_style("Table Title Note", WD_STYLE_TYPE.PARAGRAPH)
    document.add_paragraph("a caption", style="Table Title Note")
    document.add_paragraph("The Title", style="Title")

    lines = _docx(tmp_path, document).splitlines()
    assert "a caption" in lines
    assert "# The Title" in lines


def test_docx_numbered_list_paragraph_is_numbered(tmp_path):
    document = docx.Document()
    numbering = document.part.numbering_part.element
    for number, fmt in (("90", "decimal"), ("91", "bullet")):
        level = _element("w:lvl", _element("w:numFmt", w_val=fmt), w_ilvl="0")
        numbering.insert(0, _element("w:abstractNum", level, w_abstractNumId=number))
        numbering.append(_element("w:num", _element("w:abstractNumId", w_val=number), w_numId=number))
        paragraph = document.add_paragraph(fmt, style="List Paragraph")
        paragraph._p.get_or_add_pPr().append(
            _element("w:numPr", _element("w:ilvl", w_val="0"), _element("w:numId", w_val=number))
        )

    lines = _docx(tmp_path, document).splitlines()
    assert "1. decimal" in lines
    assert "- bullet" in lines


# ------------------------------------------------------------------- .pptx


def _deck(tmp_path, fill):
    from pptx import Presentation
    from pptx.util import Inches

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[6])
    frame = slide.shapes.add_textbox(0, 0, Inches(4), Inches(2)).text_frame
    frame.text = "Results"
    fill(frame)
    path = tmp_path / "p.pptx"
    deck.save(path)
    return PptxEngine().convert(path, {})


def test_pptx_negative_numbers_keep_their_sign(tmp_path):
    def fill(frame):
        for text in ("-15%", "-500,000 THB", "• bullet", "- dash bullet"):
            frame.add_paragraph().text = text

    lines = _deck(tmp_path, fill).splitlines()
    assert "- -15%" in lines
    assert "- -500,000 THB" in lines
    assert "- bullet" in lines
    assert "- dash bullet" in lines


def test_pptx_runs_join_without_invented_spaces(tmp_path):
    def fill(frame):
        paragraph = frame.add_paragraph()
        for text, bold in (("(", False), ("Note", True), (")", False)):
            run = paragraph.add_run()
            run.text, run.font.bold = text, bold
        paragraph.add_line_break()
        paragraph.add_run().text = "next"

    assert "- (**Note**) next" in _deck(tmp_path, fill)


def test_pptx_field_text_is_kept(tmp_path):
    from lxml import etree

    def fill(frame):
        paragraph = frame.add_paragraph()
        paragraph.add_run().text = "Date: "
        ns = "http://schemas.openxmlformats.org/drawingml/2006/main"
        field = etree.SubElement(paragraph._p, f"{{{ns}}}fld", id="{0}", type="datetime1")
        etree.SubElement(field, f"{{{ns}}}t").text = "2026"

    assert "Date: 2026" in _deck(tmp_path, fill)


def test_pptx_slide_number_is_never_the_title():
    from types import SimpleNamespace

    from pptx.enum.shapes import PP_PLACEHOLDER

    def shape(kind, idx):
        return SimpleNamespace(
            is_placeholder=True, has_text_frame=True, placeholder_format=SimpleNamespace(type=kind, idx=idx)
        )

    assert not PptxEngine._is_title_shape(shape(PP_PLACEHOLDER.SLIDE_NUMBER, 13))
    assert PptxEngine._is_title_shape(shape(PP_PLACEHOLDER.VERTICAL_TITLE, 13))
    assert PptxEngine._is_title_shape(shape(PP_PLACEHOLDER.CENTER_TITLE, 0))


# -------------------------------------------------------------------- Excel


def _xlsx(tmp_path, rows, merges=(), edit=None, name="b.xlsx"):
    book = openpyxl.Workbook()
    for row in rows:
        book.active.append(row)
    for merge in merges:
        book.active.merge_cells(merge)
    path = tmp_path / "raw.xlsx"
    book.save(path)
    target = tmp_path / name
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w") as out:
        for entry in source.namelist():
            data = source.read(entry)
            out.writestr(entry, edit(entry, data) if edit else data)
    return target


def test_excel_merged_category_column_is_data_not_header(tmp_path):
    rows = [["Region", "Item", "Qty"]] + [["North" if i == 0 else None, f"item{i}", i] for i in range(9)]
    output = ExcelEngine().convert(_xlsx(tmp_path, rows, ["A2:A10"]), {})

    assert "| Region | Item | Qty |" in output
    assert "| North | item0 | 0 |" in output
    assert "| North | item8 | 8 |" in output


def test_excel_grouped_header_below_a_filled_row_is_still_folded(tmp_path):
    rows = [
        ["Dept", "Sales", "2026"], ["No.", "Name", "Score", None], [None, None, "Mid", "Final"], [1, "A", 40, 50],
    ]
    output = ExcelEngine().convert(_xlsx(tmp_path, rows, ["A2:A3", "B2:B3", "C2:D2"]), {})

    assert "| No. | Name | Score / Mid | Score / Final |" in output


def test_excel_whole_column_merge_does_not_swallow_the_sheet(tmp_path):
    rows = [["All", "Item", "Qty"]] + [[None, f"item{i}", i] for i in range(12)]
    output = ExcelEngine().convert(_xlsx(tmp_path, rows, ["A1:A13"]), {})

    assert "| All | item11 | 11 |" in output


@pytest.mark.parametrize("dimension", [b"", b'<dimension ref="A1"/>'])
def test_excel_columns_survive_a_missing_or_wrong_dimension(tmp_path, dimension):
    def edit(entry, data):
        return re.sub(rb"<dimension[^>]*/>", dimension, data) if "worksheets/sheet" in entry else data

    output = ExcelEngine().convert(_xlsx(tmp_path, [["a", "b", "c"], [1, 2, 3]], edit=edit), {})
    assert "| a | b | c |" in output
    assert "| 1 | 2 | 3 |" in output


def test_excel_percent_format_applies_to_whole_numbers():
    assert format_cell_value(1, "0%") == "100%"
    assert format_cell_value(True, "0%") is True
    assert format_cell_value(1.5, None) == "1.5"


def test_xlsx_saved_with_an_xls_name_still_converts(tmp_path):
    path = _xlsx(tmp_path, [["a", "b", "c"]], name="wrong.xls")
    assert "| a | b | c |" in ExcelEngine().convert(path, {})


def test_chart_sheets_and_relative_targets_do_not_lose_merges(tmp_path):
    book = openpyxl.Workbook()
    book.create_chartsheet("Chart", 0)
    path = tmp_path / "c.xlsx"
    book.save(path)
    target = tmp_path / "c2.xlsx"
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(target, "w") as out:
        for entry in source.namelist():
            data = source.read(entry)
            if entry == "xl/_rels/workbook.xml.rels":
                data = data.replace(b"/xl/worksheets/", b"../xl/./worksheets\\")
            out.writestr(entry, data)

    assert sheet_xml_paths(target) == ["xl/worksheets/sheet1.xml"]


def test_damaged_sheet_xml_is_a_conversion_error(tmp_path):
    def edit(entry, data):
        return data[: len(data) // 2] if "worksheets/sheet" in entry else data

    with pytest.raises(ConversionError):
        ExcelEngine().convert(_xlsx(tmp_path, [["a", "b", "c"]] * 50, edit=edit), {})


def test_csv_quoted_field_keeps_its_line_break(tmp_path):
    path = _write(tmp_path, "a.csv", b'name,addr\n"x","123 Main St\nApt 4B"\n')
    output = ExcelEngine().convert(path, {})
    assert "StApt" not in output
    assert re.search(r"123 Main St(<br>| )Apt 4B", output)


def test_csv_conversion_can_be_cancelled(tmp_path):
    import threading

    event = threading.Event()
    event.set()
    path = _write(tmp_path, "a.csv", b"a,b\n" * 2000)
    with pytest.raises(ConversionError, match="cancel"):
        ExcelEngine().convert(path, {"_cancel_event": event})


# ----------------------------------------------------------- .doc and RTF


def test_doc_emoji_does_not_shift_later_structure(tmp_path):
    smile = "\U0001F600"
    path = _write(tmp_path, "e.doc", build_doc([
        ("hello " + smile * 5, "para", {}),
        ("Heading", "para", {"istd": 1}),
        ("a", "cell", {}), ("b", "cell", {}), ("", "rowend", {}),
        ("1", "cell", {}), ("2", "cell", {}), ("", "rowend", {}),
        ("plain BOLD " + smile, "para", {"chp": [(6, 4, {BOLD: 1})]}),
        ("the end", "para", {}),
    ]))
    output = DocEngine().convert(path, {})

    assert "hello " + smile * 5 in output
    assert "# Heading" in output
    assert "| a | b |" in output and "| 1 | 2 |" in output
    assert "plain **BOLD** " + smile in output
    assert output.rstrip().endswith("the end")
    output.encode("utf-8")


def test_doc_table_definition_sprm_does_not_hide_the_next_ones():
    body = bytes(23)
    sprms = struct.pack("<HH", 0xD608, len(body) + 1) + body  # [MS-DOC] cb counts one byte more
    assert _parse_sprms(sprms + struct.pack("<HB", 0x2416, 1)) == {0x2416: 1}


def test_doc_long_tab_list_sprm_is_skipped_exactly():
    tabs = bytes([255, 1]) + bytes(4) + bytes([2]) + bytes(6)
    assert _parse_sprms(struct.pack("<H", 0xC615) + tabs + struct.pack("<HB", 0x2416, 1)) == {0x2416: 1}


def test_doc_table_without_a_last_row_mark_keeps_its_cells():
    def cell(text):
        return _Para(text, in_table=True, ends_cell=True)

    end = _Para("", in_table=True, row_end=True)
    lines = "\n".join(render_paragraphs([cell("a"), end, cell("last"), _Para("prose"), cell("n"), end]))
    assert lines.index("last") < lines.index("prose") < lines.index("| n |")


def test_doc_text_before_a_page_break_keeps_its_heading(tmp_path):
    path = _write(tmp_path, "b.doc", build_doc([("Chapter\x0c", "para", {"istd": 1}), ("x", "para", {})]))
    assert "# Chapter" in DocEngine().convert(path, {})


def test_doc_field_code_that_spans_paragraphs_is_not_printed(tmp_path):
    path = _write(tmp_path, "f.doc", build_doc([
        ("\x13 SECRETCODE one", "para", {}), ("two \x14shown\x15", "para", {}), ("after", "para", {}),
    ]))
    output = DocEngine().convert(path, {})
    assert "SECRETCODE" not in output and "two" not in output
    assert "shown" in output and "after" in output


def test_doc_overlapping_pieces_do_not_multiply_memory(monkeypatch):
    from doc2md.engine import doc_engine
    from doc2md.engine.doc_engine import _Piece, _WordBinary

    monkeypatch.setattr(doc_engine, "_MAX_TEXT", 100_000)

    document = _WordBinary(b"x" * 1000, b"")
    document.ccp_text = 1500
    document.pieces = [_Piece(n * 1000, (n + 1) * 1000, 0, True) for n in range(5000)]
    assert len(document.text()) == 1500
    document.ccp_text = 0xFFFFFFFF
    with pytest.raises(ConversionError, match="too large"):
        document.text()


def test_doc_one_damaged_paragraph_page_does_not_lose_the_text(tmp_path):
    data = bytearray(build_doc([("still here", "para", {})]))
    page = data.index(b"s\0t\0i\0l\0l\0") - 0x400 + 6 * 512
    data[page + 511] = 250  # a run count no page can hold
    assert "still here" in DocEngine().convert(_write(tmp_path, "d.doc", bytes(data)), {})


def test_rtf_surrogate_pair_becomes_one_character():
    text = rtf_to_text(rb"{\rtf1\ansi hi \u-10179?\u-8704? end}")
    assert text == "hi \U0001F600 end"


@pytest.mark.parametrize("code", [b"-99999", b"99999999", b"-10179"])
def test_rtf_bad_unicode_escape_is_replaced(code):
    text = rtf_to_text(rb"{\rtf1\ansi a\u" + code + rb"?b}")
    assert text == "a�b"


def test_rtf_one_bad_byte_does_not_spoil_the_thai_around_it():
    assert rtf_to_text(rb"{\rtf1\ansi\ansicpg874 \'ca\'c7\'ff\'ca}") == "สว�ส"


def test_rtf_utf8_code_page_negative_uc_and_escaped_newline():
    assert rtf_to_text(rb"{\rtf1\ansi\ansicpg65001 \'e0\'b8\'81}") == "ก"
    assert rtf_to_text(rb"{\rtf1\ansi\uc-1 all of this stays}") == "all of this stays"
    assert rtf_to_text(b"{\\rtf1\\ansi one\\\r\ntwo}") == "one\n\ntwo"


# --------------------------------------------------------------------- .ppt


def _ppt(tmp_path, token=None, user=b"", extra=()):
    import olefile

    source = _write(tmp_path, "s.ppt", build_ppt([("Title", ["point"], [])]))
    with olefile.OleFileIO(str(source)) as ole:
        streams = {name: ole.openstream(name).read() for name in ("PowerPoint Document", "Current User")}
    current = bytearray(streams["Current User"])
    if token is not None:
        struct.pack_into("<I", current, 12, token)
    current[28:28 + len(user)] = user
    streams["Current User"] = bytes(current)
    streams.update(dict.fromkeys(extra, b"x"))
    return _write(tmp_path, "t.ppt", build_cfb(streams))


def test_ppt_encryption_is_read_from_the_header_token(tmp_path):
    with pytest.raises(ConversionError, match="Password"):
        PptEngine().convert(_ppt(tmp_path, token=0xF3D1C4DF), {})


def test_ppt_user_name_does_not_look_like_encryption(tmp_path):
    assert "Title" in PptEngine().convert(_ppt(tmp_path, token=0xE391C05F, user=b"Encrypted Bob"), {})


def test_ppt_record_walk_stays_inside_the_data():
    record = struct.pack("<HHI", 0, 0x0FA0, 4) + b"abcd"
    found = list(_walk(record, 0, len(record) + 500))
    assert [(kind, stop) for kind, _i, _b, stop, _c in found] == [(0x0FA0, len(record))]


# ------------------------------------------------------------------ zip bomb


@pytest.mark.parametrize("name", ["simple_docx", "deck", "book"])
def test_archive_that_unpacks_too_large_is_refused(tmp_path, monkeypatch, simple_docx, name):
    if name == "deck":
        _deck(tmp_path, lambda frame: None)
    path = {"simple_docx": simple_docx, "deck": tmp_path / "p.pptx"}.get(name) or _xlsx(tmp_path, [["a"]])
    monkeypatch.setattr(base, "MAX_UNPACKED_XML", 100)
    result = Converter().convert_file(path)
    assert not result.success
    assert "too large" in result.error
