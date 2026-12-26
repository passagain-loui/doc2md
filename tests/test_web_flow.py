"""HTML and e-mail: sentences stay whole, lists nest, nothing is dropped or doubled."""

import time

from doc2md.core.converter import Converter
from doc2md.engine.code_engine import CodeEngine
from doc2md.engine.web_engine import WebEngine


def _html(tmp_path, body):
    path = tmp_path / "p.html"
    path.write_text(f"<html><body>{body}</body></html>", encoding="utf-8")
    return WebEngine().convert(path, {}).split("\n", 2)[2]


def test_inline_tags_stay_in_their_sentence(tmp_path):
    output = _html(tmp_path, "<p>Visit <a href='http://x'>site</a> now, <b>very <i>bold</i></b>, un<b>glued</b>.</p>")
    assert output.strip() == "Visit [site](http://x) now, **very *bold***, un**glued**."


def test_spaces_inside_emphasis_move_outside_the_markers(tmp_path):
    assert _html(tmp_path, "<p>a<b> b </b>c</p>").strip() == "a **b** c"


def test_block_inside_an_inline_tag_is_its_own_paragraph(tmp_path):
    assert _html(tmp_path, "one<span><div>two</div></span>three").strip() == "one\n\ntwo\n\nthree"


def test_nested_lists_keep_their_levels(tmp_path):
    output = _html(tmp_path, "<ul><li>A<ol><li>A1</li><li>A2</li></ol></li><li>B</li></ul>")
    assert output.strip() == "- A\n  1. A1\n  2. A2\n- B"


def test_list_placed_directly_in_a_list_is_kept(tmp_path):
    assert "  - child" in _html(tmp_path, "<ul><li>A</li><ul><li>child</li></ul></ul>")


def test_deeply_nested_lists_are_fast_and_complete(tmp_path):
    started = time.perf_counter()
    output = _html(tmp_path, "<ul><li>x" * 60 + "DEEPEST" + "</li></ul>" * 60)
    assert time.perf_counter() - started < 5
    assert "DEEPEST" in output


def test_extreme_nesting_never_escapes_as_a_raw_error(tmp_path):
    path = tmp_path / "deep.html"
    path.write_text("<html><body>" + "<div><b>" * 3000 + "end" + "</b></div>" * 3000 + "</body></html>")
    result = Converter().convert_file(path)
    assert result.success or "Recursion" not in result.error


def test_nested_table_text_appears_once_per_table_level(tmp_path):
    output = _html(tmp_path, "<table><tr><td>out</td><td><table><tr><td>INNER</td></tr></table></td></tr></table>")
    assert output.count("INNER") == 1


def test_page_wrapped_in_a_form_keeps_its_content(tmp_path):
    output = _html(tmp_path, "<form><h1>T</h1><p>content</p><select><option>noise</option></select></form>")
    assert "# T" in output and "content" in output
    assert "noise" not in output


def test_pre_block_holding_a_fence_is_not_broken_out_of(tmp_path):
    assert "````\n```\nx\n```\n````" in _html(tmp_path, "<pre>```\nx\n```</pre>")


def test_every_text_part_of_a_mixed_email_is_kept(tmp_path):
    path = tmp_path / "m.eml"
    path.write_bytes(
        b"From: a@x\r\nTo: b@x\r\nSubject: s\r\nMIME-Version: 1.0\r\n"
        b'Content-Type: multipart/mixed; boundary="B"\r\n\r\n'
        b'--B\r\nContent-Type: multipart/alternative; boundary="C"\r\n\r\n'
        b"--C\r\nContent-Type: text/plain\r\n\r\nfirst\r\n"
        b"--C\r\nContent-Type: text/html\r\n\r\n<p>first as html</p>\r\n--C--\r\n"
        b"--B\r\nContent-Type: text/html\r\n\r\n<p>second <b>part</b></p>\r\n--B--\r\n"
    )
    output = WebEngine().convert(path, {})
    assert "first" in output and "first as html" not in output
    assert "second **part**" in output


def test_json_holding_a_fence_is_not_broken_out_of(tmp_path):
    path = tmp_path / "a.json"
    path.write_text('{"a": "```"}')
    assert "````json\n" in CodeEngine().convert(path, {})


def test_ini_style_file_without_extension_is_not_called_json(tmp_path):
    path = tmp_path / ".gitconfig"
    path.write_text("[user]\nname = x\n")
    output = CodeEngine().convert(path, {})
    assert "invalid JSON" not in output and "```text" in output
