"""Workbooks and other zip files that are small on the disk and large when unpacked."""

import hashlib
import io
import tracemalloc
import zipfile

import openpyxl
import pytest

import engine
import files
import flow
from conftest import at
from test_engine import excel, rows, unknown
from test_second_look import NOT_SEEN, passed, row, stays

TOO_LARGE = "압축을 풀면 너무 커서 읽을 수 없는 파일입니다."
MB = 1024 * 1024


def workbook(content=None, **parts):
    """The bytes of a workbook. parts: more parts, or others in place of its own ("xl/styles.xml" is xl_styles)."""
    book, whole = openpyxl.Workbook(), io.BytesIO()
    for line in content or excel(5):
        book.active.append(line)
    book.save(whole)
    return packed({**{i: zipfile.ZipFile(whole).read(i) for i in zipfile.ZipFile(whole).namelist()},
                   **{name.replace("_", "/", 1) + ".xml": data for name, data in parts.items()}})


def packed(parts, method=zipfile.ZIP_DEFLATED):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", method) as z:
        for name, part in parts.items():
            z.writestr(name, part)
    return data.getvalue()


def claims_less(data, name, size):
    """The same file, but it says that this part is only so large when unpacked."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        info = z.getinfo(name)
    place = data.rindex(b"PK\x01\x02", 0, data.rindex(name.encode()))
    assert data[place + 24:place + 28] == info.file_size.to_bytes(4, "little")
    return data[:place + 24] + size.to_bytes(4, "little") + data[place + 28:]


def memory_for(work):
    tracemalloc.start()
    try:
        work()
    except files.Unreadable:
        pass
    finally:
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    return peak


def of_0_1_0(data):
    """The fingerprint as 0.1.0 made it. It is stored, so it must not change."""
    digest = hashlib.sha256()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for name in sorted(n for n in z.namelist() if not n.startswith("docProps/")):
                digest.update(name.encode() + b"\0" + z.read(name))
        return digest.hexdigest()
    except Exception:
        return hashlib.sha256(data).hexdigest()


def _twice():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z, pytest.warns(UserWarning):
        z.writestr("a", "1")
        z.writestr("a", "22")
    return data.getvalue()


@pytest.mark.parametrize("data", [
    workbook(), workbook(excel(3000)), packed({"b": "x" * 5000, "a/": "", "a/가.txt": "나", "docProps/core.xml": "z"}),
    packed({"a": bytes(range(256)) * 999}, zipfile.ZIP_STORED), _twice(), workbook()[:-30], b"no zip", b"",
    workbook().replace(b"sheet1", b"sheet2", 1), claims_less(workbook(), "xl/styles.xml", 100),
], ids=["workbook", "larger", "folders", "stored", "twice", "cut", "no zip", "empty", "damaged", "wrong size"])
def test_fingerprints_stay_as_they_were(data):
    assert files.fingerprint(data, "excel") == of_0_1_0(data)
    assert files.fingerprint(data, "file") == files.fingerprint(data, "csv") == hashlib.sha256(data).hexdigest()


def test_a_fingerprint_does_not_hold_the_unpacked_file():
    data = packed({"xl/media/a.bin": bytes(40 * MB)})
    assert memory_for(lambda: files.fingerprint(data, "excel")) < 5 * MB


def test_a_part_larger_than_it_says_is_not_unpacked_whole():
    data = claims_less(workbook(xl_styles=bytes(60 * MB)), "xl/styles.xml", 1000)
    assert memory_for(lambda: files.parse(data, "excel")) < 5 * MB


READERS = {"fingerprint": lambda data: files.fingerprint(data, "excel"), "parse": lambda data: files.parse(data, "excel"),
           "sheet names": files.sheet_names}


@pytest.mark.parametrize("read", READERS.values(), ids=READERS)
def test_a_workbook_is_read_up_to_the_limit(monkeypatch, read):
    data = workbook()
    monkeypatch.setattr(files, "MAX_UNPACKED", 1000)
    with pytest.raises(files.Unreadable, match=TOO_LARGE) as error:
        read(data)
    assert not isinstance(error.value, files.Broken)


def sizes(data):
    return {part.filename: part.file_size for part in zipfile.ZipFile(io.BytesIO(data)).infolist()}


@pytest.mark.parametrize("read", READERS.values(), ids=READERS)
@pytest.mark.parametrize("content", [excel(5), excel(3000), [["합계"], ["=1+1"]]], ids=["small", "large", "formula"])
def test_every_part_counts_once(monkeypatch, read, content):
    """openpyxl opens a sheet twice: for its size, and for its rows."""
    data, opened, real = workbook(content), set(), files._Parts.open
    monkeypatch.setattr(files._Parts, "open", lambda parts, name, *a: opened.add(name) or real(parts, name, *a))
    read(data)
    if read is READERS["fingerprint"]:
        opened = {name for name in sizes(data) if not name.startswith("docProps/")}
    whole = sum(sizes(data)[name] for name in opened)
    monkeypatch.setattr(files, "MAX_UNPACKED", whole)
    read(data)
    if read is not files.sheet_names:  # which reads only the beginning of a sheet
        monkeypatch.setattr(files, "MAX_UNPACKED", whole - 1)
        with pytest.raises(files.Unreadable, match=TOO_LARGE):
            read(data)


@pytest.mark.parametrize("read", [READERS["parse"], READERS["sheet names"]])
def test_a_part_does_not_count_once_for_any_number_of_sheets(monkeypatch, read):
    """A thousand sheets may name the same part."""
    data = workbook()
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        parts = {name: z.read(name) for name in z.namelist()}
    book = parts["xl/workbook.xml"]
    sheet = book[book.index(b"<sheet "):book.index(b"/>", book.index(b"<sheet ")) + 2]
    parts["xl/workbook.xml"] = book.replace(sheet, b"".join(
        sheet.replace(b'name="Sheet"', b'name="S%d"' % i) for i in range(1000)))
    monkeypatch.setattr(files, "MAX_UNPACKED", 2 * sum(map(len, parts.values())))
    with pytest.raises(files.Unreadable, match=TOO_LARGE):
        read(packed(parts))


@pytest.mark.parametrize("read", READERS.values(), ids=READERS)
def test_the_limit_is_for_what_comes_out_of_all_parts_together(monkeypatch, read):
    """The sizes written in the file do not count, nor do parts that are never unpacked."""
    monkeypatch.setattr(files, "MAX_UNPACKED", MB)
    read(claims_less(workbook(), "xl/theme/theme1.xml", 50 * MB))
    data = workbook(**{f"xl_media/{i}": bytes(6 * MB // 10) for i in range(2)})
    if read is READERS["fingerprint"]:
        with pytest.raises(files.Unreadable, match=TOO_LARGE):
            read(data)
    else:
        read(data)


# --- texts, which a workbook keeps in one place ---------------------------------------------

MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def with_texts(body, cells=2):
    """A workbook whose shared strings are this XML. Its first cells show them."""
    names = "".join(f'<row><c t="s"><v>{i}</v></c></row>' for i in range(cells))
    with zipfile.ZipFile(io.BytesIO(workbook())) as z:
        parts = {name: z.read(name) for name in z.namelist()}
    parts["[Content_Types].xml"] = parts["[Content_Types].xml"].replace(b"</Types>", (
        '<Override PartName="/xl/sharedStrings.xml" ContentType="application/vnd.openxmlformats-officedocument'
        '.spreadsheetml.sharedStrings+xml"/></Types>').encode())
    parts["xl/sharedStrings.xml"] = f'<x:sst xmlns:x="{MAIN}" xmlns="{MAIN}">'.encode() + body + b"</x:sst>"
    parts["xl/worksheets/sheet1.xml"] = f'<worksheet xmlns="{MAIN}"><sheetData>{names}</sheetData></worksheet>'.encode()
    return packed(parts)


@pytest.mark.parametrize("texts,cells", [
    (b"<si><t>head</t></si><x:si><r><t>two </t></r><r><rPr><b/></rPr><t>runs_x005F_</t></r></x:si><si/>", 3),
    (b"".join(b"<si><t>%d</t></si>" % i for i in range(50_000)), 50_000)], ids=["kinds", "many"])
def test_texts_are_read_as_openpyxl_reads_them(texts, cells):
    data = with_texts(texts, cells)
    sheet = openpyxl.load_workbook(io.BytesIO(data), read_only=True).active
    expected = [row[0] for row in sheet.iter_rows(values_only=True)]
    assert len(expected) == cells and files.parse(data, "excel").text == "\n".join(t for t in expected if t)


@pytest.mark.parametrize("read", [READERS["parse"], READERS["sheet names"]])
@pytest.mark.parametrize("texts", [b"<si><t>ab</t></si>" * 100_000, b"<si/>" * 100_000, b"<si/><si><t>" + b"a" * 90_000 + b"</t></si>"],
                         ids=["short", "empty", "long"])
def test_all_texts_together_have_a_limit(monkeypatch, read, texts):
    data = with_texts(texts)
    read(data)
    monkeypatch.setattr(files, "MAX_TEXTS", 80_000)
    with pytest.raises(files.Unreadable, match=TOO_LARGE) as error:
        read(data)
    assert not isinstance(error.value, files.Broken)


@pytest.mark.parametrize("inside", [b"<r/>", b"<r>", b"a", b" "], ids=["tags", "nested", "letters", "nothing"])
def test_a_single_text_has_a_limit_too(inside):
    """Its parts take up to a hundred times their size until it ends."""
    data = with_texts(b"<si>" + inside * (12 * MB // len(inside)) + b"</si>")
    with pytest.raises(files.Unreadable, match=TOO_LARGE) as error:
        files.parse(data, "excel")
    assert not isinstance(error.value, files.Broken)


def test_the_longest_text_that_fits_in_a_cell_is_read():
    """32,767 letters, each with a format of its own."""
    runs = '<r><rPr><b/><sz val="11"/><color rgb="FF112233"/><rFont val="맑은 고딕"/><family val="3"/></rPr><t>가</t></r>' * 32_767
    assert len(runs.encode()) < files.MAX_TEXT
    assert files.parse(with_texts(b"<si><t>a</t></si><si>" + runs.encode() + b"</si>"), "excel").cut_cell


def test_a_text_that_many_cells_show_is_held_once():
    """A cell names a shared text in some twenty bytes, however long the text is."""
    cells, long, blank = 3000, "가" * 32_766 + "끝", " " * 32_767
    names = "".join(f'<row><c t="s"><v>{i % 3}</v></c><c t="s"><v>3</v></c></row>' for i in range(cells))
    with zipfile.ZipFile(io.BytesIO(with_texts("".join(f"<si><t xml:space='preserve'>{text}</t></si>" for text in (
            "머리", long, blank, "짧음")).encode()))) as z:
        parts = {name: z.read(name) for name in z.namelist()}
    parts["xl/worksheets/sheet1.xml"] = f'<worksheet xmlns="{MAIN}"><sheetData>{names}</sheetData></worksheet>'.encode()
    data, found = packed(parts), []
    assert memory_for(lambda: found.append(files.parse(data, "excel"))) < 20 * MB, "each time it was 64 KB"
    assert found[0].rows == cells - 1 and found[0].cut_cell and found[0].header == ["머리", "짧음"]
    assert all(text in found[0].text for text in ("머리", "가끝", "짧음"))


def as_one_text(rows):
    """What files._table made of the rows in 0.1.1."""
    kept = [["" if v is None else str(v) for v in row] for row in rows]
    kept = [cells for cells in kept if not all(map(files.is_blank, cells))]
    return ("\n".join("\n".join(cells) for cells in kept), len(kept) - 1, [files.norm(c.strip()) for c in kept[0]],
            any(files._cell_is_full(c) for cells in kept for c in cells))


def test_a_table_is_what_it_was():
    long, full = "이름이 아주 길어 여러 칸에 되풀이되는 거래처 " * 3, "나" * files.EXCEL_CELL_LIMIT
    for rows_ in ([[long, " 짧음 "], [long, None, 3], [None, "\u200b" * 99], [long, "끝", 2.5]],
                  [["머리"], [full], [full], ["\u200b" * files.EXCEL_CELL_LIMIT]], [["머리"], [" " * files.EXCEL_CELL_LIMIT]],
                  [["\U0001f600" * (files.EXCEL_CELL_LIMIT // 2) + "a"], [1]]):
        text, rows_count, header, cut = as_one_text(rows_)
        table = files._table(iter(rows_))
        assert (table.rows, table.header, table.cut_cell) == (rows_count, header, cut)
        assert set(table.text.split("\n")) - {""} == set(text.split("\n")) - {""}, "every word is found as before"


@pytest.mark.parametrize("read", READERS.values(), ids=READERS)
@pytest.mark.parametrize("method", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_other_kinds_of_packing_are_not_unpacked(read, method):
    data = packed({"[Content_Types].xml": bytes(40 * MB)}, method)
    assert memory_for(lambda: read(data)) < 5 * MB
    with pytest.raises(files.Unreadable, match="엑셀이 쓰지 않는 방식") as error:
        read(data)
    assert not isinstance(error.value, files.Broken)


@pytest.mark.parametrize("read", [READERS["parse"], READERS["sheet names"]])
def test_a_part_that_is_held_whole_has_a_limit_of_its_own(monkeypatch, read):
    data = workbook(xl_styles=b" " * 3 * MB)
    monkeypatch.setattr(files, "MAX_PART", 2 * MB)
    with pytest.raises(files.Unreadable, match=TOO_LARGE) as error:
        read(data)
    assert not isinstance(error.value, files.Broken)
    assert files.parse(workbook(excel(60_000)), "excel").rows == 60_000, "rows are not held whole"


def test_the_limits_leave_room_for_real_workbooks():
    assert files.MAX_UNPACKED == 1024 * MB and files.MAX_PART == 64 * MB
    assert files.MAX_TEXTS == 1024 * MB and files.MAX_TEXT == 8 * MB


# --- in a check --------------------------------------------------------------------

@pytest.fixture
def small_limit(monkeypatch):
    return lambda: monkeypatch.setattr(files, "MAX_UNPACKED", 1000)


def test_no_first_verdict_on_a_workbook_that_is_too_large(world, small_limit):
    world.rule("*.xlsx")
    world.write("결과.xlsx", workbook(), at("08:50"))
    small_limit()
    unknown(world, TOO_LARGE)
    assert "50MB" not in flow._to_do(TOO_LARGE) and "직접 열어 확인하세요" in flow._to_do(TOO_LARGE)


def test_an_early_result_stays_when_its_workbook_became_too_large(world, small_limit):
    passed(world, "결과.xlsx", workbook())
    before = row(world), world.store.known(1)
    world.write("결과.xlsx", workbook(excel(9)), at("08:55"))
    small_limit()
    stays(world, "09:01", "09:06")
    assert (row(world), world.store.known(1)) == before
    stays(world, "09:11", said=f"{NOT_SEEN} 결과.xlsx: {TOO_LARGE}")
    assert row(world)["sha"] == before[0]["sha"] and world.store.known(1) == before[1]


@pytest.mark.parametrize("name", ["결과.zip", "결과.docx", "결과.pptx"])
def test_other_zip_files_have_no_limit(world, small_limit, name):
    small_limit()
    passed(world, name, packed({"a": bytes(5000)}), opaque=True)
    world.write(name, new := packed({"a": bytes(6000)}), at("08:55"))
    stays(world, said=f"08:55 수정: {name}")
    assert row(world)["sha"] == hashlib.sha256(new).hexdigest()


def test_a_source_that_is_too_large_is_not_compared(world, small_limit):
    source = world.write("원본.xlsx", workbook(), at("08:00"), world.other)
    world.rule(source=str(source))
    world.write("결과.csv", rows(9), at("08:50"))
    small_limit()
    unknown(world, f"원본 파일을 확인하지 못했습니다. {TOO_LARGE}")


def test_a_rule_can_be_saved_next_to_a_workbook_that_is_too_large(world, small_limit):
    world.write("옛 결과.xlsx", workbook(), at("08:00", 13))
    small_limit()
    rule = world.rule("*.xlsx")
    assert world.store.known(rule.id) == {} and engine.test_example(
        engine.replace(rule, example=str(world.folder / "옛 결과.xlsx"))).reason == TOO_LARGE
