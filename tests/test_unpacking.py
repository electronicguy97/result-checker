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
    monkeypatch.setattr(files, "MAX_UNPACKED", sum(i.file_size for i in zipfile.ZipFile(io.BytesIO(data)).infolist()))
    read(data)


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
    assert files.MAX_UNPACKED == 2 * 1024 * MB and files.MAX_PART == 64 * MB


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
