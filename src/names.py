"""From one file name to the name condition of a rule: which parts change with every new file, and which tell bots apart.

Too narrow a condition is noticed at the first deadline ("no new file"). Too wide a one looks normal although a file is
missing. So a number becomes "*" only when something shows that it changes; if nothing does, it stays and the user is asked.
"""

import os
import re
from datetime import datetime

import files

NUMBER, OTHERS = "number", "others"  # what the user should look at

_YEAR, _MM, _DD = r"(?:19|20)\d\d", r"(?:0[1-9]|1[0-2])", r"(?:0[1-9]|[12]\d|3[01])"
_MONTH, _DAY, _HOUR = r"(?:0?[1-9]|1[0-2])", r"(?:0?[1-9]|[12]\d|3[01])", r"(?:[01]\d|2[0-3])"
_60 = r"[0-5]\d"
_TIME = rf"(?:[ _T-]{{1,3}}{_HOUR}[-:.]{_60}(?:[-:.]{_60})?(?!\d))"
_KOREAN_TIME = r"(?:[ _-]*\d{1,2}\s*시(?:\s*\d{1,2}\s*분)?(?:\s*\d{1,2}\s*초)?)"
_DATE = re.compile(  # what cannot be anything but a date, with the time behind it
    rf"(?<!\d)(?:"
    rf"\d{{2,4}}\s*년(?:\s*{_MONTH}\s*월(?:\s*{_DAY}\s*일|\s*[1-6]\s*주차?)?|\s*[1-4]\s*분기|\s*\d{{1,2}}\s*주차)?{_KOREAN_TIME}?"
    rf"|{_MONTH}\s*월(?:\s*{_DAY}\s*일|\s*[1-6]\s*주차?)?{_KOREAN_TIME}?"
    rf"|[1-4]\s*분기|\d{{1,2}}\s*주차"
    rf"|{_YEAR}(?P<sep>[-._ /]){_MONTH}(?P=sep){_DAY}(?!\d){_TIME}?"
    rf"|{_YEAR}{_MM}{_DD}(?:(?=(?:{_HOUR}(?:{_60}(?:{_60}(?:\d{{3}})?)?)?)?(?!\d))){_TIME}?"
    rf"|{_YEAR}{_MM}(?!\d)|{_YEAR}[-.]{_MM}(?![-.\d]|\s*[A-Za-z가-힣])"
    rf")")
_NUMBER = re.compile(r"\d\d([-._])\d\d\1\d\d(?!\d)|(?<![A-Za-z\d])\d{1,2}[-.]\d{1,2}(?![-.]?\d)|\d+")
_MARK = "\0"  # stands for a date while a name is taken apart
# Words that may change like a date. They are not understood, only pointed out.
_WORDS = re.compile(
    r"(?<![A-Za-z])(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec|january|february|march|april|june|july|august"
    r"|september|october|november|december|(?:mon|tues|wednes|thurs|fri|satur|sun)day|mon|tue|wed|thu|fri|sat|sun)(?![A-Za-z])"
    r"|[월화수목금토일]요일|[(\[][월화수목금토일][)\]]|[상하]반기|[상중하]순|오전|오후", re.IGNORECASE)


class _Name:
    def __init__(self, filename, made=None):
        stem, self.ext = os.path.splitext(files.norm(filename))
        self.made = made
        self.dates = tuple(m.group(0) for m in _DATE.finditer(stem))
        text = _DATE.sub(_MARK, stem)
        self.numbers = [m.group(0) for m in _NUMBER.finditer(text)]
        self.between = re.split("\1", _NUMBER.sub("\1", text))  # the texts around the numbers
        self.day = self.dates or made and made.date()

    @property
    def shape(self):
        return [t.lower() for t in self.between], self.ext.lower()


def is_only_numbers(filename):
    """True for names such as "20260113.csv" or "03.json", which say nothing but a date or a count."""
    name = _Name(filename)
    return bool(name.dates or name.numbers) and not re.search(rf"[^\s._(){_MARK}-]", "".join(name.between))


def _is_clock(k, name):
    """True if number k stands right behind a date and can be read as a time, with or without seconds."""
    return bool(re.search(rf"{_MARK}[ _T-]{{0,3}}$", name.between[k]) and re.fullmatch(
        rf"{_HOUR}{_60}(?:{_60}(?:\d{{3}})?)?", name.numbers[k]))


def _says_when(k, name, strict):
    """True if number k is the day, year or time at which its own file was made. strict is for a single file, whose
    number may be near by chance."""
    number, made = name.numbers[k], name.made
    if made is None:
        return False
    if name.between[k + 1].startswith("일") and number == str(made.day):
        return True
    groups = re.split(r"[-._]", number)
    digits = "".join(g.zfill(2) for g in groups)
    if _is_clock(k, name):
        minutes = abs(int(digits[:2]) * 60 + int(digits[2:4]) - made.hour * 60 - made.minute)
        return min(minutes, 1440 - minutes) <= (10 if strict else 90)
    guesses = []
    if len(digits) == 4:
        if digits == str(made.year):
            return True
        guesses = [(f"{year}{digits}", "%Y%m%d") for year in (made.year - 1, made.year, made.year + 1)]
    elif len(digits) == 6:
        guesses = [(digits, "%y%m%d")]
    elif len(digits) in (10, 13) and digits.isdecimal():
        return abs(int(digits[:10]) - made.timestamp()) < 86400
    for text, form in guesses:
        try:
            if abs((datetime.strptime(text, form).date() - made.date()).days) <= (1 if strict else 7):
                return True
        except ValueError:
            pass
    return False


def _changes(k, name, family):
    """(True if number k changes with every file, True if that is certain). family: names alike but for numbers.

    Certain means that every file of the folder says the same. Anything else is shown to the user.
    """
    def rest(n):
        return [v for i, v in enumerate(n.numbers) if i != k and not _is_clock(i, n)]
    alike = [n for n in family if rest(n) == rest(name)]
    days = {}
    for other in alike:
        days.setdefault(other.numbers[k], set()).add(other.day)
    all_back = all(len(d) > 1 for d in days.values())  # every number came back on another day
    crowded = len(set().union(*days.values())) < max(sum(map(len, days.values())), len(alike))  # several files on one day
    if _is_clock(k, name):
        if crowded and all_back and len(days) > 1:
            return False, False  # two bots at fixed times, or two shops
        return True, not crowded and all(_says_when(k, n, len(alike) == 1) for n in alike)
    if any(len(d) > 1 for d in days.values()):
        return False, all_back
    if crowded:
        return False, False  # 1팀 and 2팀, or one bot that ran twice
    if all(_says_when(k, n, False) for n in alike):
        return True, len(alike) > 1 or _says_when(k, name, True)
    before, after = name.between[k], "".join(name.between[k + 1:])
    counts = re.search(r"(^|[\s_(\[#.-])$", before) and not re.search(r"\w", after)  # where a running number stands
    if counts and len(days) >= 3 and all(v.isdecimal() for v in days):
        order = [n.made for n in sorted(alike, key=lambda n: int(n.numbers[k]))]
        if None not in order and order == sorted(order):
            return True, len(days) > 3  # every day the next number
    return False, False


def _doubtful_dates(name, family):
    """True if a part taken for a date may tell bots apart: a bare "3분기" or "2주차" always, and any part without a day
    if files of one day differ in it."""
    for i, date in enumerate(name.dates):
        if re.fullmatch(r"\d+\s*(?:분기|주차)", date):
            return True
        if "일" in date or len(re.sub(r"\D", "", date)) >= 8:
            continue
        for n in family:
            if name.made and n.made and n.made.date() == name.made.date() and n.numbers == name.numbers and (
                    n.dates[:i] + n.dates[i + 1:] == name.dates[:i] + name.dates[i + 1:]) and n.dates[i] != date:
                return True
    return False


def _one_a_day(name, family):
    """True if names that are only numbers can all come from one bot."""
    days = [n.day for n in family]
    return len(set(days)) == len(days) and bool(
        name.dates or len(days) > 2 or len(name.numbers) == 1 and _says_when(0, name, True))


def suggest(filename, neighbours=None):
    """(pattern, doubt). neighbours is {name: when the file was made} of the folder. doubt is "", NUMBER or OTHERS."""
    ext = os.path.splitext(filename)[1]
    others = {files.norm(n): made for n, made in (neighbours or {}).items()}
    name = _Name(filename, others.get(files.norm(filename)))
    if is_only_numbers(filename):
        family = [_Name(o, made) for o, made in others.items() if is_only_numbers(o)] or [name]
        pattern, doubt = "*" + ext, "" if _one_a_day(name, family) else NUMBER
    else:
        family = [n for n in (_Name(o, made) for o, made in others.items()) if n.shape == name.shape] or [name]
        doubt, pattern = NUMBER if _WORDS.search("".join(name.between)) else "", name.between[0]
        for k, number in enumerate(name.numbers):
            changes, certain = _changes(k, name, family)
            doubt = doubt if certain else NUMBER
            pattern += ("*" if changes else number) + name.between[k + 1]
        pattern = re.sub(r"\*(?:[-_. T]?\*)+", "*", pattern.replace(_MARK, "*")) + name.ext
    if _doubtful_dates(name, family):
        doubt = NUMBER
    if not doubt:
        fits = files.pattern_regex(pattern)
        if any(fits.fullmatch(o) and not _same_kind(filename, o) for o in others):
            doubt = OTHERS
    return pattern, doubt


def _same_kind(filename, other):
    if is_only_numbers(filename):
        return is_only_numbers(other)
    a, b = _Name(filename), _Name(other)
    return a.shape == b.shape


def of_one_bot(rule, matched):
    """The files that look like the example's. "*.csv", made for "20260113.csv", also fits unrelated files."""
    example = os.path.basename(rule.example)
    if rule.pattern != "*" + os.path.splitext(example)[1] or not is_only_numbers(example):
        return matched
    return {name: stat for name, stat in matched.items() if is_only_numbers(name)}


def is_another_kind(rule, filename):
    """True if a file that fits the name condition does not look like the example it was made for."""
    example = os.path.basename(rule.example)
    return bool(example) and files.pattern_regex(rule.pattern).fullmatch(files.norm(example)) is not None and (
        not _same_kind(example, filename))
