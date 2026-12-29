"""Read-only access to watched files, and parsing of what is inside them."""

import csv
import ctypes
import hashlib
import io
import msvcrt
import os
import re
import sys
import unicodedata
import warnings
import zipfile
from ctypes import wintypes
from dataclasses import dataclass, field
from datetime import date
from itertools import islice, zip_longest

from openpyxl.cell.text import Text
from openpyxl.reader.excel import ExcelReader
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula
from openpyxl.xml.constants import SHARED_STRINGS, SHEET_MAIN_NS
from openpyxl.xml.functions import iterparse

MAX_BYTES = 50 * 1024 * 1024
# A small file can unpack to thousands of times its size. Real workbooks of 50 MB unpack to about 0.8 GB at the most.
MAX_UNPACKED = 1024 * 1024 * 1024
# The different texts of a workbook are all held in memory. Those of real workbooks of 50 MB take up to about 0.7 GB.
MAX_TEXTS = 1024 * 1024 * 1024
TEXT_EXTRA = 16  # bytes for the place of each in the list
MAX_TEXT = 8 * 1024 * 1024  # of one of them in the file. Until it ends its parts can take a hundred times as much.
MAX_PART = 64 * 1024 * 1024  # of a workbook's styles and the like, which take some 25 times their size in memory
PIECE = 65536  # bytes to unpack at once
EXCEL_CELL_LIMIT = 32767
LONG = 32  # letters of a cell. In the file a cell that shows a text takes some twenty bytes, however long the text is.
CSV_EXT = {".csv", ".tsv"}
EXCEL_EXT = {".xlsx", ".xlsm"}
OPAQUE_EXT = {
    ".pdf", ".doc", ".docx", ".hwp", ".hwpx", ".ppt", ".pptx", ".xls", ".xlsb", ".zip",
    ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".heic", ".svg",
}

csv.field_size_limit(MAX_BYTES)
warnings.filterwarnings("ignore", module="openpyxl")


class Busy(Exception):
    """The file is locked or moving; look again at the next check."""


class Unreadable(Exception):
    """There is no basis for a verdict. The message is shown to the user."""


class Broken(Unreadable):
    """The whole file was read, but its form is damaged."""


def norm(text):
    return unicodedata.normalize("NFC", text)


# --- names -----------------------------------------------------------------

def readable(name):
    """The name without halves of letters. Windows takes such names; the database, and so a reason, cannot hold them."""
    return re.sub("[\ud800-\udfff]", "\ufffd", name)


def pattern_regex(pattern):
    # Only "*" is special. fnmatch would also treat "[...]" in real file names as a set.
    parts = (re.escape(p) for p in norm(pattern.strip()).split("*"))
    return re.compile(".*".join(parts), re.IGNORECASE | re.DOTALL)


def snapshot(folder, pattern):
    """Return {name: (size, mtime_ns)} for matching files. Raises OSError if the folder is unreachable."""
    regex = pattern_regex(pattern)
    found = {}
    with os.scandir(folder) as entries:
        for entry in entries:
            if entry.name.startswith("~$") or not regex.fullmatch(norm(entry.name)):
                continue
            try:
                # os.stat asks the file itself; the directory entry lags while a writer has it open.
                if entry.is_file():
                    st = os.stat(entry.path)
                    found[entry.name] = (st.st_size, st.st_mtime_ns)
            except FileNotFoundError:
                continue
    return found


# --- shared, read-only open ------------------------------------------------

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_CreateFile = _kernel32.CreateFileW
_CreateFile.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
]
_CreateFile.restype = wintypes.HANDLE
_GENERIC_READ = 0x80000000
_SHARE_ALL = 0x1 | 0x2 | 0x4  # read, write, delete/rename
_OPEN_EXISTING = 3
_INVALID_HANDLE = ctypes.c_void_p(-1).value
_CLOUD_ONLY = 0x400000  # FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS


def open_shared(path):
    handle = _CreateFile(str(path), _GENERIC_READ, _SHARE_ALL, None, _OPEN_EXISTING, 0, None)
    if handle == _INVALID_HANDLE:
        code = ctypes.get_last_error()
        if code in (32, 33):
            raise Busy("다른 프로그램에서 사용 중인 파일입니다.")
        if code in (2, 3):
            raise Busy("파일이 없어졌습니다.")
        raise Unreadable("파일을 열 수 없습니다. 권한이 없거나 접근에 실패했습니다.")
    return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY), "rb")


def read_bytes(path):
    """Read a whole file and close it at once. Returns (data, (size, mtime_ns))."""
    try:
        if os.stat(path).st_file_attributes & _CLOUD_ONLY:
            raise Unreadable("클라우드에만 있고 이 PC에 내려받지 않은 파일입니다.")
    except FileNotFoundError:
        raise Busy("파일이 없어졌습니다.") from None
    except OSError:
        raise Unreadable("파일을 열 수 없습니다. 권한이 없거나 접근에 실패했습니다.") from None
    with open_shared(path) as f:
        before = os.fstat(f.fileno())
        if before.st_size > MAX_BYTES:
            raise Unreadable("50MB를 초과하는 파일입니다.")
        try:
            data = f.read(MAX_BYTES + 1)
        except OSError:
            raise Busy("다른 프로그램에서 사용 중인 파일입니다.") from None
        after = os.fstat(f.fileno())
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns) or len(data) != after.st_size:
        raise Busy("파일을 저장하는 중입니다.")
    return data, (after.st_size, after.st_mtime_ns)


# --- where a file came from (hints only) --------------------------------------

def was_downloaded(path):
    """True if Windows marked the file as coming from the internet."""
    try:
        with open_shared(f"{path}:Zone.Identifier") as f:
            return re.search(rb"ZoneId=[34]", f.read(4096)) is not None
    except (Busy, Unreadable, OSError):  # no mark
        return False


def was_overwritten(path):
    """True if the file was created on an earlier day than its last change."""
    try:
        stat = os.stat(path)
    except OSError:
        return False
    return date.fromtimestamp(stat.st_birthtime) < date.fromtimestamp(stat.st_mtime)


# --- content ---------------------------------------------------------------

@dataclass
class Content:
    text: str = ""
    header: list = field(default_factory=list)
    rows: int | None = None  # None when the file is not a table
    cut_cell: bool = False


_INVISIBLE = dict.fromkeys(map(ord, "\ufeff\u200b\0"))


def is_blank(text):
    return not text.translate(_INVISIBLE).strip()


def decode(data):
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            raise Broken("글자를 읽을 수 없습니다. 손상된 파일입니다.") from None
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        # Valid UTF-8 up to a half-written last letter was cut off. But a short CP949 text can look like it: a pair of its
        # bytes reads as an accented letter, never as a Korean one (or as the mark that UTF-8 files may begin with).
        whole = data[:len(data) - len(e.object) + e.start].decode("utf-8") if e.reason == "unexpected end of data" else ""
        if any(c >= "\u0800" or c >= "\x80" and not c.isalpha() for c in whole):
            raise Broken("파일 끝이 잘려 있습니다.") from None
        try:
            text = data.decode("cp949")
        except UnicodeDecodeError:
            raise Broken("글자를 읽을 수 없습니다. 손상됐거나 지원하지 않는 형식입니다.") from None
        if not whole.isascii():  # either of the two, so neither damaged nor fine
            raise Unreadable("글자를 읽을 수 없습니다. 손상됐거나 지원하지 않는 형식입니다.") from None
    if "\0" in text:
        raise Broken("글자를 읽을 수 없습니다. 손상됐거나 지원하지 않는 형식입니다.")
    return text


def _cell_is_full(text):
    # Excel counts UTF-16 units, some writers count characters.
    return len(text) == EXCEL_CELL_LIMIT or (
        EXCEL_CELL_LIMIT // 2 <= len(text) < EXCEL_CELL_LIMIT
        and len(text.encode("utf-16-le", "surrogatepass")) // 2 == EXCEL_CELL_LIMIT
    )


def _table(rows):
    content = Content(rows=0)
    # Any number of cells may show the same text of a workbook. A long one is looked at once and kept once.
    texts, long, blank = [], {}, {}
    for row in rows:
        cells = ["" if v is None else str(v) for v in row]
        for c in cells:
            if len(c) >= LONG and c not in blank:
                blank[c] = is_blank(c)
        if all(blank[c] if len(c) >= LONG else is_blank(c) for c in cells):
            continue
        for c in cells:
            if len(c) >= LONG and c not in long:
                long[c] = None
                content.cut_cell = content.cut_cell or _cell_is_full(c)
        texts.append("\n".join(c for c in cells if len(c) < LONG))
        if content.header:
            content.rows += 1
        else:
            names = {c: norm(c.strip()) for c in dict.fromkeys(cells)}
            content.header = [names[c] for c in cells]
    content.text = "\n".join([*texts, *long])
    return content


def _csv_rows(text):
    first = next((line for line in text.splitlines() if line.strip()), "")
    delimiter = max(",\t;", key=first.count)
    try:
        return list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True))
    except csv.Error as e:
        if "unexpected end of data" in str(e):
            for other in ",\t;" if text.count('"') % 2 == 0 else "":  # an odd one was never closed, however it is read
                try:
                    rows = list(csv.reader(io.StringIO(text, newline=""), delimiter=other, strict=True))
                except csv.Error:
                    continue
                if len(widths := {len(row) for row in rows if row}) == 1 and widths.pop() > 1:
                    # Either of the two, so neither damaged nor fine. The rows of a guess are never counted.
                    raise Unreadable("CSV 파일을 읽을 수 없습니다. 칸을 나누는 기호가 분명하지 않습니다.") from None
            raise Broken("CSV 파일이 손상됐습니다. 닫히지 않은 따옴표가 있습니다.") from None
    # Loosely quoted but complete files are common; accept them.
    return list(csv.reader(io.StringIO(text, newline=""), delimiter=delimiter))


def _is_formula(value):
    return isinstance(value, (ArrayFormula, DataTableFormula)) or (isinstance(value, str) and value.startswith("="))


class _Part:
    """One part of a workbook, unpacked in small pieces and only up to a limit."""

    def __init__(self, part, archive, counted):
        self.part, self.archive, self.size, self.limit = part, archive, 0, MAX_UNPACKED
        self.counted = counted  # so much of it was unpacked, and counted for the archive, before

    def read(self, size=-1):
        if size < 0:  # to be held in memory whole
            self.limit = MAX_PART
            return b"".join(iter(lambda: self.read(PIECE), b""))
        piece = self.part.read(min(size, PIECE))
        self.size += len(piece)
        self.archive.unpacked += max(0, min(len(piece), self.size - self.counted))
        if self.size > self.limit or self.archive.unpacked > MAX_UNPACKED:
            raise _too_large()
        return piece

    def close(self):
        self.part.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class _Parts(zipfile.ZipFile):
    def __init__(self, file):
        super().__init__(file)
        self.unpacked = 0  # by all parts together; the sizes written in the file may be wrong
        self.opened = {}

    def open(self, name, *args, **kw):
        """A part counts once although openpyxl opens a sheet twice: for its size, and for its rows. From the third time
        on it counts again, because any number of sheets may name the same part."""
        _check_method(self.getinfo(name))
        before = self.opened.setdefault(name, [])
        part = _Part(super().open(name, *args, **kw), self, before[0].size if len(before) == 1 else 0)
        before.append(part)
        return part


class _Reader(ExcelReader):
    def read_strings(self):
        """What openpyxl's own does, with limits on the memory it takes."""
        found = self.package.find(SHARED_STRINGS)
        if found is None:
            return
        texts, taken = [], 0
        with self.archive.open(found.PartName[1:]) as part:
            part.limit = MAX_TEXT
            events = iterparse(part, ("start", "end"))
            _, table = next(events)
            for event, node in events:
                if event == "end" and node.tag == f"{{{SHEET_MAIN_NS}}}si":
                    texts.append(Text.from_tree(node).content.replace("x005F_", ""))
                    table.clear()  # openpyxl keeps an empty shell of each, which is more than most texts
                    taken += sys.getsizeof(texts[-1]) + TEXT_EXTRA
                    if taken > MAX_TEXTS:
                        raise _too_large()
                    part.limit = part.size + MAX_TEXT  # for the next one
        self.shared_strings = texts


def _open_workbook(data, data_only=False):
    """openpyxl's load_workbook for reading, with limits on what it unpacks."""
    reader = _Reader(io.BytesIO(data), read_only=True, data_only=data_only)
    reader.archive = _Parts(io.BytesIO(data))
    reader.read()
    return reader.wb


def _excel_rows(data, sheet):
    def raw(data_only):
        book = _open_workbook(data, data_only)
        ws = next((s for s in book.worksheets if s.title == sheet), None) if sheet else book.worksheets[0]
        if ws is None:
            raise KeyError(sheet)
        ws.reset_dimensions()  # some writers record a wrong size, which would hide rows
        return ws.iter_rows(values_only=True)

    calculated = None
    for i, row in enumerate(raw(False)):
        if calculated is None and any(map(_is_formula, row)):
            calculated = islice(raw(True), i, None)
        if calculated is not None:
            # Prefer the saved result of a formula; bots often leave it uncalculated.
            row = [
                c if _is_formula(v) and c is not None else v
                for v, c in zip_longest(row, next(calculated, ()))
            ]
        yield row


def sheet_names(data):
    try:
        return [s.title for s in _open_workbook(data).worksheets]
    except Unreadable:
        raise
    except Exception:
        raise Unreadable("엑셀 파일을 열 수 없습니다. 손상됐거나 암호가 설정되어 있습니다.") from None


def _too_large():
    return Unreadable("압축을 풀면 너무 커서 읽을 수 없는 파일입니다.")


def _check_method(part):
    # Workbooks may only use these two. The others can unpack a few bytes to gigabytes in one step.
    if part.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise Unreadable("엑셀이 쓰지 않는 방식으로 압축되어 읽을 수 없는 파일입니다.")


def fingerprint(data, kind):
    """SHA-256 of the content. Excel files embed their save time, so that part is left out. Raises Unreadable for a
    workbook that is too large when unpacked."""
    digest = hashlib.sha256()
    if kind == "excel":
        try:
            size = 0  # of what comes out: the sizes written in the file may be wrong
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                for name in sorted(n for n in z.namelist() if not n.startswith("docProps/")):
                    _check_method(z.getinfo(name))
                    digest.update(name.encode() + b"\0")
                    with z.open(name) as part:
                        while piece := part.read(PIECE):
                            digest.update(piece)
                            size += len(piece)
                            if size > MAX_UNPACKED:
                                raise _too_large()
            return digest.hexdigest()
        except Unreadable:
            raise
        except Exception:
            digest = hashlib.sha256()  # not a readable workbook: use the raw bytes
    digest.update(data)
    return digest.hexdigest()


class MissingSheet(Exception):
    pass


def parse(data, kind, sheet=""):
    """Parse file bytes. kind is "file" (text), "csv" or "excel"."""
    if kind == "excel":
        try:
            return _table(_excel_rows(data, sheet))
        except KeyError as e:
            if sheet and e.args == (sheet,):
                raise MissingSheet(sheet) from None
            raise Broken("엑셀 파일을 열 수 없습니다. 손상됐거나 암호가 설정되어 있습니다.") from None
        except Unreadable:
            raise
        except Exception as e:
            encrypted = data.startswith(b"\xd0\xcf\x11\xe0") and "EncryptedPackage".encode("utf-16-le") in data
            raise (Unreadable if encrypted or isinstance(e, MemoryError) else Broken)(
                "엑셀 파일을 열 수 없습니다. 손상됐거나 암호가 설정되어 있습니다.") from None
    text = decode(data)
    if kind == "csv":
        content = _table(_csv_rows(text))
        content.text = text + "\n" + content.text  # raw text too: quotes are doubled inside CSV cells
        return content
    return Content(text=text)


def kind_of(path):
    ext = os.path.splitext(path)[1].lower()
    return "csv" if ext in CSV_EXT else "excel" if ext in EXCEL_EXT else "file"


def is_opaque(path, data):
    """True for files whose text we do not claim to read (PDF, Word, images, other binaries)."""
    if os.path.splitext(path)[1].lower() in OPAQUE_EXT:
        return True
    try:
        decode(data)
    except Unreadable:
        return True
    return False
