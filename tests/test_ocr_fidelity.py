"""OCR and PDF paths must not lose, reorder or invent text when one part fails."""

import sys
import types
import warnings
from types import SimpleNamespace

import pytest
from PIL import Image, ImageDraw

from doc2md.core import ocr_diagnostics, ocr_setup, ocr_text, review
from doc2md.core.errors import ConversionError, split_warning
from doc2md.core.quality import QualityMetrics
from doc2md.engine import ocr_engine, pdf_engine
from doc2md.engine.ocr_engine import OcrEngine
from doc2md.engine.pdf_engine import PdfEngine

MISSING = RuntimeError("Failed loading language 'tha'")


def _fake_tesseract(monkeypatch, **functions):
    fake = types.ModuleType("pytesseract")
    fake.Output = SimpleNamespace(DICT="dict")
    fake.pytesseract = SimpleNamespace(tesseract_cmd="")
    for name, function in functions.items():
        setattr(fake, name, function)
    monkeypatch.setitem(sys.modules, "pytesseract", fake)
    return fake


def _raise(exc):
    def function(*args, **kwargs):
        raise exc

    return function


# ---------------------------------------------------------------- transparency


@pytest.fixture
def transparent(tmp_path):
    image = Image.new("RGBA", (80, 40), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((10, 10, 30, 20), fill=(0, 0, 0, 255))
    path = tmp_path / "t.png"
    image.save(path)
    return path


def test_transparent_background_becomes_white_not_black(transparent, tmp_path):
    with Image.open(OcrEngine._normalized_rgb(transparent, tmp_path)) as image:
        assert image.getpixel((0, 0)) == (255, 255, 255)
        assert image.getpixel((15, 15)) == (0, 0, 0)


@pytest.mark.parametrize("reader", [ocr_text.recognize, ocr_text.recognize_image])
def test_readers_see_ink_on_white_for_a_transparent_image(transparent, monkeypatch, reader):
    corners = []

    def see(image, **kwargs):
        corners.append(image.convert("L").getpixel((0, 0)))
        return {"text": []}

    _fake_tesseract(monkeypatch, image_to_data=see, image_to_string=lambda *a, **k: "")
    reader(transparent, "eng")
    assert corners[0] == 255


# ---------------------------------------------------------------------- rules


def test_a_strip_shorter_than_a_rule_holds_no_rule():
    solid = Image.new("L", (10, 4), 255)
    assert ocr_text._runs_along(solid, 10, 1).getbbox() is None
    assert ocr_text._runs_along(solid, 10, 0).getbbox() == (0, 0, 10, 4)


def test_ink_on_both_edges_is_not_joined_into_one_run():
    strip = Image.new("L", (12, 1), 0)
    for x in (0, 1, 2, 9, 10, 11):
        strip.putpixel((x, 0), 255)
    assert ocr_text._runs_along(strip, 6, 0).getbbox() is None


# ----------------------------------------------------------- tables on a page


def _table(top):
    box = (0, top, 100, top + 40)
    return SimpleNamespace(bbox=box, rows=[SimpleNamespace(cells=[box])])


def test_a_table_that_could_not_be_read_stays_in_the_prose(tmp_path, monkeypatch):
    path = tmp_path / "p.png"
    Image.new("RGB", (200, 200), "black").save(path)
    tables = [_table(0), _table(100)]
    grids = {id(tables[0]): [["read"]], id(tables[1]): None}
    monkeypatch.setattr(pdf_engine, "_grid_from_table_ocr", lambda t, *a: grids[id(t)])
    seen = []

    def recognize(target, language):
        with Image.open(target) as image:
            seen.append((image.getpixel((50, 20)), image.getpixel((50, 120))))
        return "prose"

    monkeypatch.setattr(pdf_engine, "recognize", recognize)
    page = SimpleNamespace(find_tables=lambda: tables)
    PdfEngine._ocr_page_with_tables(path, [page], 0, 1.0, "eng")

    assert seen == [((255, 255, 255), (0, 0, 0))]  # only the table that was read is masked


def test_a_table_with_no_markdown_does_not_hide_its_area(tmp_path, monkeypatch):
    pdfplumber = pytest.importorskip("pdfplumber")
    tables = [_table(0), _table(100)]
    page = SimpleNamespace(find_tables=lambda: tables)
    document = SimpleNamespace(pages=[page])
    monkeypatch.setattr(pdfplumber, "open", lambda path: _Context(document))
    monkeypatch.setattr(pdf_engine, "_safe_extract", lambda t: [["a", "b"]] if t is tables[0] else [])
    excluded = []
    monkeypatch.setattr(pdf_engine, "_text_outside_tables", lambda page, found, buggy: excluded.append(found))
    PdfEngine()._extract_tables(tmp_path / "x.pdf", {})

    assert excluded == [[tables[0]]]


class _Context:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self.value

    def __exit__(self, *exc):
        return False


def test_a_small_table_holding_a_checkbox_is_not_a_page_frame():
    small = SimpleNamespace(bbox=(0, 0, 200, 100), rows=[SimpleNamespace(cells=[(0, 0, 100, 100), (100, 0, 200, 100)])])
    checkbox = SimpleNamespace(bbox=(5, 5, 15, 15), rows=[SimpleNamespace(cells=[(5, 5, 15, 15)])])
    assert small in pdf_engine._without_frame_tables([small, checkbox])


def test_a_cell_is_read_again_without_its_borders(monkeypatch):
    page = Image.new("RGB", (400, 300), "white")
    box = (20, 20, 120, 120)
    ImageDraw.Draw(page).rectangle(box, outline="black", width=2)
    table = SimpleNamespace(bbox=box, rows=[SimpleNamespace(cells=[box])])
    word = {
        "text": ["a"], "conf": [96], "block_num": [1], "par_num": [1], "line_num": [1],
        "left": [40], "top": [40], "width": [10], "height": [20],
    }
    _fake_tesseract(monkeypatch, image_to_data=lambda *a, **k: word)
    monkeypatch.setattr(pdf_engine, "TABLE_SHORT_TEXT_MAX_CHARS", 3)
    crops = []
    monkeypatch.setattr(pdf_engine, "_reread_short_cell", lambda crop, *a: crops.append(crop) or "สี")
    pdf_engine._grid_from_table_ocr(table, page, 1.0, "tha")

    assert crops[0].convert("L").getextrema() == (255, 255)


# ----------------------------------------------------------- missing language


def test_a_missing_language_is_reported_not_read_as_an_empty_cell(monkeypatch):
    fake = _fake_tesseract(monkeypatch, image_to_string=_raise(MISSING), image_to_data=_raise(MISSING))
    image = Image.new("RGB", (40, 40), "white")
    with pytest.raises(RuntimeError, match="loading language"):
        ocr_text.recognize_region(image, "tha")
    with pytest.raises(RuntimeError, match="loading language"):
        pdf_engine._grid_from_table_ocr(_table(0), image, 0.4, "tha")
    fake.image_to_string = _raise(RuntimeError("crashed on this crop"))
    assert ocr_text.recognize_region(image, "tha") == ""


def test_one_failing_short_cell_keeps_its_plain_read(monkeypatch):
    _fake_tesseract(monkeypatch, image_to_data=_raise(RuntimeError("crashed on this crop")))
    monkeypatch.setattr(pdf_engine, "recognize_region", lambda image, language: "a")
    image = Image.new("RGB", (100, 60), "white")
    ImageDraw.Draw(image).rectangle((40, 20, 60, 40), fill="black")
    assert pdf_engine._reread_short_cell(image, "tha+eng", 1.0) == "a"


def test_an_image_read_without_thai_says_so_and_reports_the_language_used(tmp_path, monkeypatch):
    path = tmp_path / "i.png"
    Image.new("RGB", (40, 40), "white").save(path)
    _fake_tesseract(monkeypatch)
    monkeypatch.setattr(OcrEngine, "_tesseract_usable", staticmethod(lambda: True))
    text = {"eng": "english half"}

    def recognize(target, language):
        if "tha" in language:
            raise MISSING
        return text[language]

    monkeypatch.setattr(ocr_engine, "recognize_image", recognize)
    output = OcrEngine().convert_structured(path, {"ocr_lang": "tha+eng"})
    warning, markdown = split_warning(output.markdown)
    assert "tha+eng" in warning and "english half" in markdown
    assert output.metrics.ocr_language == "eng"
    assert output.metrics.ocr_pages_success == 1

    text["eng"] = ""
    output = OcrEngine().convert_structured(path, {"ocr_lang": "tha+eng"})
    assert output.metrics.ocr_pages_empty == 1
    assert "no readable text" in split_warning(output.markdown)[0]


@pytest.mark.parametrize("language", ["../../evil", "tha+..\\x", "-c foo", "tha eng", "tha/../x", "C:/x"])
def test_an_ocr_language_that_is_not_a_name_is_refused(language):
    with pytest.raises(ConversionError, match="OCR language"):
        OcrEngine.language({"ocr_lang": language})
    with pytest.raises(ConversionError, match="OCR language"):
        PdfEngine._ocr_language({"ocr_lang": language})


@pytest.mark.parametrize("language", ["tha+eng", "chi_sim", "script/Thai"])
def test_real_ocr_languages_are_accepted(language):
    assert OcrEngine.language({"ocr_lang": language}) == language
    assert PdfEngine._ocr_language({"ocr_lang": language}) == language


def test_language_folder_is_let_go_when_it_lacks_the_next_language(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr_setup, "find_tesseract", lambda: "tesseract")
    monkeypatch.setattr(ocr_setup, "user_tessdata_dir", lambda: tmp_path)
    monkeypatch.setenv("TESSDATA_PREFIX", "C:/system")
    (tmp_path / "tha.traineddata").write_bytes(b"x" * ocr_setup.MIN_TRAINEDDATA_BYTES)
    ocr_setup.prepare_tesseract("tha")
    assert ocr_setup.os.environ["TESSDATA_PREFIX"] == str(tmp_path)
    ocr_setup.prepare_tesseract("jpn")
    assert ocr_setup.os.environ["TESSDATA_PREFIX"] == "C:/system"


def test_tesseract_is_never_looked_up_relative_to_the_current_folder(tmp_path, monkeypatch):
    monkeypatch.setattr(ocr_setup.shutil, "which", lambda name: None)
    monkeypatch.delenv("DOC2MD_NO_TESSERACT_SEARCH", raising=False)
    monkeypatch.chdir(tmp_path)
    relative = ocr_setup.Path("Programs/Tesseract-OCR/tesseract.exe")
    relative.parent.mkdir(parents=True)
    relative.write_bytes(b"MZ")
    monkeypatch.setattr(ocr_setup, "KNOWN_LOCATIONS", [relative])
    assert ocr_setup.find_tesseract() is None


# ---------------------------------------------------------------- diagnostics


def _message(**facts):
    return ocr_diagnostics._build_message(ocr_diagnostics.OcrDiagnostics(**facts))[0]


def test_diagnostics_never_say_no_backend_when_there_is_one():
    tesseract = {"tesseract_found": True, "pytesseract_installed": True, "active_backend": "tesseract"}
    none = "ยังไม่มี OCR backend"
    thai = _message(**tesseract, tesseract_languages=["tha"], thai_ready=True, english_ready=False)
    neither = _message(**tesseract, tesseract_languages=["jpn"], thai_ready=False, english_ready=False)
    unchecked = _message(rapidocr_installed=True, thai_ready=False, english_ready=False)
    assert "เฉพาะภาษาไทย" in thai
    assert none not in neither and "Tesseract" in neither
    assert none not in unchecked and "RapidOCR" in unchecked
    assert _message(thai_ready=False, english_ready=False) == none


# --------------------------------------------------------- one bad page or run


class _Pages:
    """A document whose page 1 cannot even be loaded."""

    def __init__(self, pages):
        self.pages = pages
        self.page_count = len(pages)

    def __len__(self):
        return len(self.pages)

    def __getitem__(self, index):
        page = self.pages[index]
        if page is None:
            raise RuntimeError("cannot load page")
        return page

    def __iter__(self):
        return (self[index] for index in range(len(self)))


def _page(text):
    return SimpleNamespace(
        get_text=lambda kind="text": text if kind == "text" else {"blocks": []},
        get_fonts=lambda *a, **k: [], rect=SimpleNamespace(width=10, height=10, x0=0, y0=0, x1=10, y1=10),
        get_image_info=lambda: [{"bbox": (0, 0, 10, 10)}],
    )


def test_a_page_that_cannot_be_loaded_does_not_lose_the_others():
    doc = _Pages([_page("first"), None, _page("third")])
    assert pdf_engine.find_sara_bug_fonts(doc) == frozenset()
    assert PdfEngine._read_text_layer(doc) == (["first", "", "third"], 1)
    assert PdfEngine()._image_only_pages(doc, ["", "", ""]) == [0, 2]


def test_a_scan_with_one_unloadable_page_reads_the_rest(tmp_path, monkeypatch):
    def pixmap(dpi):
        return SimpleNamespace(save=lambda path: Image.new("RGB", (10, 10), "white").save(path))

    doc = _Pages([SimpleNamespace(get_pixmap=pixmap), None])
    monkeypatch.setattr(PdfEngine, "_ocr_unavailable_reason", staticmethod(lambda: None))
    monkeypatch.setattr(pdf_engine, "prepare_tesseract", lambda language: None)
    monkeypatch.setattr(pdf_engine, "recognize", lambda path, language: "read")
    _fake_tesseract(monkeypatch)
    lines, warning = PdfEngine()._render_scanned_pdf(tmp_path / "x.pdf", doc, {"pdf_tables": False})
    assert "read" in lines and "1 of 2" in warning


def test_pages_with_no_readable_text_layer_are_reported(tmp_path, monkeypatch):
    import pymupdf

    path = tmp_path / "x.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 80), "enough text to be a text document " * 3)
    doc.new_page()
    doc.save(str(path))
    doc.close()
    monkeypatch.setattr(PdfEngine, "_read_text_layer", staticmethod(lambda doc, buggy=None: (["text " * 40, ""], 1)))
    monkeypatch.setattr(PdfEngine, "_image_only_pages", lambda self, *a, **k: [])
    warning, _ = split_warning(PdfEngine().convert(path, {"pdf_tables": False}))
    assert "1 page(s) could not be read" in warning


def test_page_counts_follow_a_late_switch_to_full_ocr(tmp_path, monkeypatch):
    import pymupdf

    path = tmp_path / "x.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 80), "enough text to be a text document " * 3)
    doc.save(str(path))
    doc.close()
    monkeypatch.setattr(pdf_engine, "thai_text_is_corrupt", lambda text: True)

    def weak(self, source, doc, pages, corrupt, images, options, metrics):
        metrics.ocr_pages_success = 0
        return pdf_engine._OcrOutcome(repaired={0: 1})

    def tables(outcome, *args):
        outcome.replaced.add(0)

    monkeypatch.setattr(PdfEngine, "_ocr_weak_pages", weak)
    monkeypatch.setattr(PdfEngine, "_repair_swapped_tables", staticmethod(tables))
    assert PdfEngine().convert_structured(path, {}).metrics.ocr_pages_success == 1


# ------------------------------------------------------ rescued runs on a page


def _boxes(*lines):
    """``image_to_data`` for whole lines ``(text, conf, left, top, right, bottom)``."""
    data = {name: [] for name in ("text", "conf", "block_num", "par_num", "line_num", "left", "top", "width", "height")}
    for number, (text, conf, left, top, right, bottom) in enumerate(lines):
        row = (text, conf, 1, 1, number, left, top, right - left, bottom - top)
        for name, value in zip(("text", "conf", "block_num", "par_num", "line_num", "left", "top", "width", "height"), row):
            data[name].append(value)
    return data


def _splice(text, data, *runs):
    return [line for line in ocr_text._splice_rescued(text, data, list(runs), {}).split("\n") if line]


def test_a_value_joins_its_own_row_when_two_rows_read_the_same():
    data = _boxes(("Total", 95, 0, 0, 50, 20), ("Total", 95, 0, 100, 50, 120))
    assert _splice("Total\nTotal", data, ((200, 100, 260, 120), [("42", 90.0)])) == ["Total", "Total   42"]


def test_the_right_one_of_two_equal_shaky_lines_is_replaced():
    data = _boxes(("xx", 10, 0, 0, 50, 20), ("middle", 95, 0, 50, 50, 70), ("xx", 10, 0, 100, 50, 120))
    result = _splice("xx\nmiddle\nxx", data, ((0, 100, 60, 120), [("real", 90.0)]))
    assert result == ["xx", "middle", "real"]


def test_a_second_run_still_finds_the_row_the_first_one_changed():
    data = _boxes(("Name", 95, 0, 0, 50, 20), ("End", 95, 0, 200, 50, 220))
    result = _splice(
        "Name\nEnd", data, ((100, 0, 150, 20), [("A", 90.0)]), ((0, 40, 60, 60), [("below", 90.0)])
    )
    assert result == ["Name   A", "below", "End"]


def test_a_run_below_a_line_edited_earlier_stays_near_it():
    data = _boxes(("One", 95, 0, 0, 50, 20), ("Tvvo", 95, 0, 40, 50, 60), ("End", 95, 0, 200, 50, 220))
    result = _splice("One\nTwo\nEnd", data, ((0, 80, 60, 100), [("below", 90.0)]))
    assert result == ["One", "Two", "below", "End"]


# ------------------------------------------------------- swapped words, engine


def test_a_run_inside_a_longer_word_is_not_swapped():
    assert ocr_text._swap_run("ผู้จัดการ Manager", "ร", "Manager", "HR", True) is None
    assert ocr_text._swap_run("2024 info", "in", "2024", "ใน", False) is None
    assert ocr_text._swap_run("119 Iu", "Iu", "119", "วัน", False) == "119 วัน"


def test_empty_words_never_become_the_word_none(monkeypatch):
    read = {"text": [None, "QM"], "conf": [-1, 95]}
    band = Image.new("L", (400, 60), 255)
    data = {
        "text": ["อห", "Manager"], "conf": [20, 95], "block_num": [1, 1], "par_num": [1, 1], "line_num": [1, 1],
        "left": [10, 45], "top": [10, 10], "width": [30, 90], "height": [30, 30],
    }
    fake = SimpleNamespace(Output=SimpleNamespace(DICT="dict"), image_to_data=lambda *a, **k: read)
    assert ocr_text._reread_latin_runs(band, data, fake) == [("อห", "Manager", "QM", True)]


@pytest.mark.parametrize("wrap", [list, "array"])
def test_rapidocr_lines_come_out_in_reading_order(tmp_path, monkeypatch, wrap):
    if wrap == "array":
        wrap = pytest.importorskip("numpy").array

    def box(x, y):
        return wrap([[x, y], [x + 50, y], [x + 50, y + 20], [x, y + 20]])

    opened = []

    def engine(path):
        with Image.open(path) as image:
            opened.append(image.size)
        return [(box(5, 100), "third", 0.9), (box(200, 3), "second", 0.9), (box(90, 0), "first", 0.9)], 0.1

    path = tmp_path / "ภาพ.jpg"
    turned = Image.Exif()
    turned[0x0112] = 6
    Image.new("RGB", (60, 30), "white").save(path, exif=turned)
    monkeypatch.setattr(OcrEngine, "_get_rapidocr", lambda self: engine)
    assert OcrEngine()._run_rapidocr(path).split() == ["first", "second", "third"]
    assert opened == [(30, 60)]  # upright


def test_no_deprecated_pillow_call_in_table_reading():
    image = Image.new("RGB", (60, 60), "black")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        pdf_engine._invert_dark_bands(image, (0, 0, 60, 60))
        pdf_engine._ink_grid(Image.new("L", (4, 4), 255), (0, 0, 4, 4))


# -------------------------------------------------------------- review markers


def test_review_confidence_is_always_a_percentage():
    assert review.extract(review.encode("x", 140.2))[1][0].confidence == 100
    assert review.extract(review.encode("x", -1))[1][0].confidence == 0


def test_private_use_characters_in_a_source_file_are_kept(tmp_path):
    from doc2md.core.converter import Converter

    path = tmp_path / "icons.py"
    path.write_text('OPEN = "\ue000"\nCLOSE = "\ue00170\ue001"\n', encoding="utf-8")
    result = Converter().convert_file(path)
    assert "\ue000" in result.markdown and result.markdown.count("\ue001") == 2
    assert result.review_lines == []
    assert result.quality == QualityMetrics()
