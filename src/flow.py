"""What to ask, what to warn about and what to tell the user. No window code, so any screen can use it.

A screen follows this order: new_draft, one_off_reason, with_names/with_when/with_conditions, engine.plan_save,
the question about AutoCheck, save, and then rule_status for every line of the list.
"""

import os
import re
import sys
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

import engine
import files
import names
import toast
import windows
from engine import NORMAL, PROBLEM, UNKNOWN, date_text, when
from store import DEFAULT_BANNED, Rule, Store

# The user must decide these. Everything else has a default that is good enough and belongs in a folded part.
ASKED = ("example", "days", "time")
FOLDED = {
    "names": ("파일 이름과 종류", ("name", "pattern", "kind", "sheet")),
    "conditions": ("문제 판정 조건", (
        "check_new", "allow_same", "check_nonempty", "min_rows", "columns", "words", "banned", "source",
        "source_sheet", "push")),
    "since": ("점검 구간", ("hours",)),
}
LATE_HOURS = int(engine.LATE_RESULT.total_seconds() // 3600)
# A weekly bot, the rarest schedule a rule can have, makes a file at least this often.
REPEATS_WITHIN = timedelta(days=8)

ONE_OFF_TITLE = "한 번만 생성된 파일로 보입니다"
ONE_OFF_ADVICE = ("반복해서 생성되는 파일이 아니면 마감마다 \"문제 있음\"으로 표시됩니다.\n"
                  "봇을 처음 실행한 경우에는 계속 진행하세요.")
AUTO_QUESTION = "자동 점검을 켜시겠습니까?"
AUTO_MEANING = ("켜면 창을 닫아도 5분마다, 그리고 Windows에 로그인할 때 점검하고 문제가 있으면 알립니다.\n"
                "켜지 않으면 목록에서 \"지금 점검\"을 누를 때만 점검합니다.\n"
                "놓친 알림이 알림 센터에 남도록 시작 메뉴에 \"결과 확인 도구\"를 추가합니다.")


class Mistake(Exception):
    """An answer that cannot be used. part is the key in FOLDED where it was given, or None."""

    def __init__(self, text, part=None):
        super().__init__(text)
        self.part = part


# --- plain words -------------------------------------------------------------

def deadline_text(deadline, now):
    return ("오늘 " if deadline.date() == now.date() else "") + when(deadline, now)


def days_text(days):
    named = {(0, 1, 2, 3, 4, 5, 6): "매일", (0, 1, 2, 3, 4): "평일", (5, 6): "주말"}.get(tuple(sorted(days)))
    return named or "매주 " + ", ".join(engine.DAY_NAMES[d] for d in sorted(days))


def when_text(rule):
    if rule.check_new:
        return f"{days_text(rule.days)} {rule.time}까지 새 파일이 있는지 점검합니다."
    return f"{days_text(rule.days)} {rule.time}에 파일을 점검합니다."


def listed(items):
    """The items in a line, or the first of a great many and how many more there are."""
    room = 25_000
    for n, item in enumerate(items):
        room -= len(item)
        if room < 0 and n:
            return f"{', '.join(items[:n])} 외 {len(items) - n:,}개"
    return ", ".join(items)


def problem_texts(rule):
    """The switched-on conditions of a rule."""
    bot_errors, own = engine.split_banned(rule.banned)
    texts = [
        rule.check_new and "새 파일 없음",
        rule.check_nonempty and "빈 파일",
        rule.min_rows and f"{rule.min_rows:,}행 미만",
        rule.columns and "필수 열 없음(" + listed(rule.columns) + ")",
        rule.source and "원본보다 행이 적음",
        rule.words and not rule.opaque and "필수 단어 없음(" + ", ".join(rule.words) + ")",
        bot_errors and not rule.opaque and "AI 봇 오류 문구",
        own and not rule.opaque and "금지 단어 있음(" + ", ".join(own) + ")",
    ]
    return [t for t in texts if t]


def folded_summary(part, rule):
    """One line that says what a folded part is set to now."""
    if part == "names":
        return f"{rule.name}, {rule.pattern}"
    if part == "conditions":
        return ", ".join(t.split("(")[0] for t in problem_texts(rule)) or "설정한 조건 없음"
    return f"마감 {rule.hours}시간 전부터" if rule.hours else f"지난 마감 {LATE_HOURS}시간 후부터 (기본)"


def next_due(store, rule, now):
    """The next deadline to come. rule may be a draft: the answer is the one the list gives once it is saved."""
    last = store.last_result(rule.id) if rule.id else None
    planned = engine.plan_save(store, rule, now).rule
    deadline = engine.window(planned, last["deadline"] if last else None)[1]
    return deadline if deadline > now else engine.next_deadline(planned, now)


def lacks_table_conditions(rule):
    """True if missing rows or columns of a table would go unnoticed."""
    return rule.kind != "file" and not (rule.min_rows or rule.columns or rule.source)


def late_hint(rule, modified):
    """A hint that the deadline is set too early for this bot, or ""."""
    if not modified or not engine.looks_late(rule, modified):
        return ""
    return f"선택한 파일은 {modified:%H:%M}에 수정됐고 마감은 {rule.time}입니다. 봇이 보통 이 시각에 끝나면 마감을 늦추세요."


# --- making a rule --------------------------------------------------------------

def _suggested_name(path):
    folder, name = os.path.split(path)
    try:
        found = files.snapshot(folder, "*" + os.path.splitext(name)[1])
    except OSError:
        found = {}
    return names.suggest(name, {n: datetime.fromtimestamp(mtime / 1e9) for n, (_, mtime) in found.items()})


def name_doubt(draft):
    """names.NUMBER or names.OTHERS if the user should look at the suggested name condition, or ""."""
    pattern, doubt = _suggested_name(draft.example)
    return doubt if pattern == draft.pattern else ""


def new_draft(path, old=None):
    """A rule for this example file. old is the draft it replaces: the user's other answers stay, see take_along."""
    folder, name = os.path.split(path)
    kind, (pattern, _) = files.kind_of(path), _suggested_name(path)
    if old and old.id is not None:
        return replace(old, folder=folder, pattern=pattern, example=path, kind=kind,
                       sheet=old.sheet if kind == "excel" else "")
    title = os.path.splitext(pattern)[0].replace("*", " ")
    title = " ".join(title.strip(" _-.").split()) or os.path.basename(folder) or name
    draft = Rule(title, folder, pattern, path, kind)
    return take_along(draft, old) if old else draft


def take_along(draft, old):
    """The draft for another example file with the answers of old that do not depend on the file. The conditions of a new
    rule are about its file, too. An older rule keeps them, whatever file shows them."""
    parts = ("days", "time", "hours", *(FOLDED["conditions"][1] if draft.id is not None else ("push",)))
    return replace(draft, **{part: getattr(old, part) for part in parts})


def needs_example(store, draft, unread=False):
    """True if the draft is not marked right, because its example was not read: as a table whose content is not looked at,
    or as a file of another kind, where only the example tells whether its content can be looked at. unread: the last
    reading of the example failed. Only a rule that is stored that way already may stay so."""
    if not (unread if draft.kind == "file" else draft.opaque):
        return False
    old = store.rule(draft.id) if draft.id else None
    return not (old and (old.opaque, old.kind, old.example) == (draft.opaque, draft.kind, draft.example))


def unread_example(draft, error):
    if "사용 중" in error or "저장하는 중" in error:
        first = "파일을 사용 중인 프로그램을 닫고 \"다음\"을 다시 누르거나 "
    elif "방식으로 압축" in error:
        first = "엑셀에서 다시 저장한 뒤 \"다음\"을 다시 누르거나 "
    elif files.kind_of(draft.example) != draft.kind:
        first = "종류가 맞는지 확인하거나 "
    else:
        first = ""
    return Mistake(f"예시 파일을 읽지 못해 저장할 수 없습니다. {error} {first}다른 파일을 선택하세요.", "names")


def with_names(draft, name, pattern, kind, sheet):
    if not name.strip() or not pattern.strip():
        raise Mistake("규칙 이름과 파일 이름을 입력하세요.", "names")
    return replace(draft, name=name.strip(), pattern=pattern.strip(), kind=kind, sheet=sheet if kind == "excel" else "")


def with_when(draft, days, time, hours=None):
    """hours is what the user typed, or None for the usual interval."""
    if not days:
        raise Mistake("요일을 하나 이상 선택하세요.")
    if hours is not None:
        if not hours.strip().isdecimal() or not 1 <= int(hours) <= 168:
            raise Mistake("1에서 168 사이의 숫자를 입력하세요.", "since")
        hours = int(hours)
    return replace(draft, days=sorted(days), time=time, hours=hours)


def with_conditions(draft, on, texts, source="", source_sheet=""):
    """on: {condition: bool}. texts: what is typed for min_rows, columns, words and banned (one item per line).

    on["bot_errors"] stands for the words in DEFAULT_BANNED, which the user cannot edit. A file whose content cannot
    be read has no fields for words: those of the draft stay.
    """
    changes = {key: on[key] for key in ("check_new", "allow_same", "check_nonempty", "push")}
    for key in ("columns", "words", "banned"):
        changes[key] = [t.strip() for t in texts.get(key, "").splitlines() if t.strip()] if on.get(key) else []
        if on.get(key) and not changes[key]:
            raise Mistake("선택한 조건의 열이나 단어를 입력하세요.", "conditions")
    if "banned" in on or "bot_errors" in on:
        banned = list(dict.fromkeys((DEFAULT_BANNED if on.get("bot_errors") else []) + changes["banned"]))
        changes["banned"] = draft.banned if set(banned) == set(draft.banned) else banned
    else:
        changes["words"], changes["banned"] = draft.words, draft.banned
    changes["min_rows"] = None
    if on.get("min_rows"):
        digits = texts["min_rows"].replace(",", "").strip()
        if not digits.isdecimal() or int(digits) < 1:
            raise Mistake("행 수는 1 이상의 숫자로 입력하세요.", "conditions")
        changes["min_rows"] = int(digits)
    if on.get("source") and not source:
        raise Mistake("비교할 원본 파일을 선택하세요.", "conditions")
    changes["source"], changes["source_sheet"] = (source, source_sheet) if on.get("source") else ("", "")
    return replace(draft, **changes)


def one_off_reason(store, rule, now, matched=None):
    """Why the example looks like a file that was made only once, or "". A hint, never a verdict.

    matched is the snapshot of the rule's pattern, if the screen already has it.
    """
    last = store.last_result(rule.id) if rule.id else None
    if last and last["state"] == NORMAL:  # this bot has already made a new file
        return ""
    if matched is None:
        try:
            matched = files.snapshot(rule.folder, rule.pattern)
        except OSError:
            return ""
    matched = names.of_one_bot(rule, matched)
    days = sorted({datetime.fromtimestamp(mtime / 1e9).date() for _, mtime in matched.values()}, reverse=True)
    if not days:
        return ""
    if now.date() - days[0] > REPEATS_WITHIN:
        year = "" if days[0].year == now.year else f"{days[0].year}년 "
        return f"최근 파일은 {year}{date_text(days[0])}에 수정됐고 그 뒤로 새 파일이 없습니다."
    if len(days) > 1 and days[0] - days[1] <= REPEATS_WITHIN:
        return ""
    if files.was_downloaded(rule.example):
        return "인터넷에서 내려받은 파일이며, 다른 날짜에 수정된 비슷한 파일이 없습니다."
    if files.was_overwritten(rule.example):
        return ""
    if len(matched) > 1 and len(days) == 1:
        return f"비슷한 이름의 파일 {len(matched):,}개가 모두 같은 날 수정됐습니다."
    return "다른 날짜에 수정된 비슷한 파일이 없습니다."


def save(data_dir, rule, now, skip_deadline=None):
    """Save a rule from any thread. Automatic checking is never touched here: ask, then use AutoCheck."""
    store = Store(data_dir)
    try:
        return engine.save_rule(store, rule, now, skip_deadline)
    finally:
        store.close()


# --- automatic checking ------------------------------------------------------------

class AutoCheck:
    """Whether Windows really runs the checker, as last seen.

    look, notices_off, turn_on and turn_off wait for Windows, so run them outside the screen's thread. The rest is for the
    screen's thread: begin before a switch, finish after it, and seen with every look.
    """

    def __init__(self, store, task_name, task_args=(), clock=engine.Clock, shortcut=None):
        self.store, self.task_name, self.task_args, self.clock = store, task_name, task_args, clock
        self.shortcut = shortcut  # a toast.Shortcut, or None for a program that must not make one
        self.on = windows.task_enabled(task_name)
        self.switching = self.shortcut_added = False
        self._changes = 0

    def look(self):
        changes = self._changes
        return changes, windows.task_enabled(self.task_name)

    def notices_off(self):
        """True only if Windows says that it will not show the notifications of the checks."""
        return bool(self.on and self.shortcut) and toast.switched_off(self.shortcut.app_id)

    def add_shortcut(self, take_over=False):
        """True if a Start menu shortcut was made. A failure is no reason to stop: the check tries again and logs it."""
        try:
            return bool(self.shortcut) and toast.ensure(self.shortcut, sys.executable, take_over)
        except OSError:
            return False

    def turn_on(self):
        self.shortcut_added = self.add_shortcut(take_over=True)
        windows.enable_task(self.task_name, self.task_args)
        return True

    def turn_off(self):
        windows.disable_task(self.task_name)
        if self.shortcut:
            try:
                toast.remove(self.shortcut)
            except OSError:  # held by another program; it only opens this one
                pass
        return False

    def begin(self):
        self.switching = True

    def finish(self, on=None):
        """on is what turn_on or turn_off returned, or None if it failed."""
        self.switching = False
        self._set(self.on if on is None else on)

    def seen(self, look):
        """Take over what look returned. True if automatic checking was switched outside this window."""
        changes, on = look
        if on == self.on or self.switching or changes != self._changes:  # the last: older than our own switch
            return False
        self._set(on)
        return True

    def _set(self, on):
        if on and not self.on:
            self.store.set("auto_since", self.clock.now().isoformat())
        self.on = on
        self._changes += 1

    def state(self):
        """switching, off, stalled, starting (no check has finished yet) or on."""
        if self.switching:
            return "switching"
        if not self.on:
            return "off"
        if engine.is_stalled(self.store, self.clock.now()):
            return "stalled"
        return "on" if self.store.get("last_check") else "starting"


# --- the list ----------------------------------------------------------------------

EARLY, AGAIN, OVERDUE = "early", "again", "overdue"


@dataclass
class Status:
    """One line of the list. The texts are ready to show; an empty one has nothing to say."""
    state: str | None  # of the last deadline that was judged; None before the first
    word: str
    reason: str
    to_do: str
    needs_action: bool
    next_check: str
    checked: str = ""
    note: str = ""
    waiting: str = ""
    last_check: str = ""
    result_id: int | None = None
    false_alarm: bool = False
    # EARLY: the file is out with a problem, but its deadline has not been judged. AGAIN: the deadline has passed
    # and the file is looked at again. OVERDUE: the first deadline has passed and nothing has looked yet.
    phase: str = ""
    other_kind: str = ""  # the accepted file, if its name does not look like the example's


_NO_PROBLEM_YET = (  # a program is still at work on the file
    "파일을 저장하는 중입니다.", "다른 프로그램에서 사용 중인 파일입니다.", "파일이 없어졌습니다.",
    "파일이 아직 바뀌는 중", "다른 프로그램이 파일을 잠그고 있음", "파일이 방금 사라짐")
_SAME = ("이전과 같습니다.", "내용이 같습니다.", "예전 그대로임", "와 같음", "과 같음")


def is_early_problem(waiting):
    """True if a check before the deadline found something wrong with a file that is already out."""
    if waiting.startswith((engine.NO_FILE_YET, "아직 새 파일 없음")):
        return waiting.endswith(_SAME)
    if waiting in ("", engine.AT_DEADLINE, "마감 때 확인함") or _is_again(waiting):
        return False
    return not waiting.endswith(_NO_PROBLEM_YET) and not waiting.startswith("파일이 아직 바뀌는 중")


def _is_again(waiting):
    return waiting.startswith((engine.AGAIN, "마감이 지났지만 다시 확인함"))


def rule_status(store, rule, now, auto_on):
    result, latest = engine.shown_result(store, rule, now), store.last_result(rule.id)
    skipped = datetime.fromisoformat(rule.skipped) if rule.skipped else None
    if skipped and latest and latest["deadline"] >= skipped:
        skipped = None  # judged again since
    not_judged = skipped and f"{deadline_text(skipped, now)} 마감은 판정하지 않습니다. 저장할 때 결과 파일이 이미 있었습니다."
    start, deadline = engine.window(rule, latest["deadline"] if latest else None)
    due = deadline_text(deadline, now)
    next_check = deadline_text(next_due(store, rule, now), now) if auto_on else "없음 (자동 점검 꺼짐)"
    waiting = store.waiting(rule.id) if start <= now else ""
    last_check = result and f"{when(result['checked_at'], now)} ({when(result['deadline'], now)} 마감)"
    state = result["state"] if result else None

    if state in (None, NORMAL) or result["false_alarm_at"]:
        if is_early_problem(waiting):
            passed = "마감이 지나 곧 판정합니다." if deadline <= now else f"{due} 마감에 판정합니다."
            return Status(
                state, "마감 전, 문제 발견", waiting, _to_do(waiting), True, next_check,
                note=f"아직 확정되지 않았습니다. {passed}", last_check=result and f"{state}, {last_check}" or "", phase=EARLY)
        if deadline <= now and _is_again(waiting) and state != PROBLEM:
            return Status(
                state, "다시 점검 중", waiting, _nothing_or_turn_on(auto_on), not auto_on, next_check,
                note=f"{due} 마감 결과입니다. 10분 안에 판정하지 못하면 \"확인 불가\"로 표시합니다.",
                last_check=result and f"{state}, {last_check}" or "", phase=AGAIN)
    overdue = f"{due} 마감은 아직 점검하지 않았습니다." if deadline <= now else ""
    if not result:
        if overdue:
            return Status(None, "점검 대기 중", overdue, _nothing_or_turn_on(auto_on), not auto_on, next_check, phase=OVERDUE)
        return Status(
            None, "다음 마감부터 점검" if skipped else "첫 마감 전", not_judged or "아직 마감 전입니다.",
            _nothing_or_turn_on(auto_on), not auto_on, next_check, waiting=waiting)
    other_kind = result["file"] if state == NORMAL and names.is_another_kind(rule, result["file"]) else ""
    word = state + (" (늦게 점검)" if result["late"] else "")
    if other_kind:
        word += ", 파일 이름 확인"
        to_do = "이 봇의 파일인지 확인하세요. 다른 봇의 파일이면 \"수정\"에서 파일 이름을 고치세요."
    elif state == NORMAL:
        to_do = _nothing_or_turn_on(auto_on)
    elif result["false_alarm_at"]:
        to_do = "같은 알림이 반복되면 \"수정\"에서 조건을 변경하세요."
    elif result["late_file"]:
        to_do = "늦게 생성되는 일이 잦으면 \"수정\"에서 마감을 늦추세요."
    else:
        to_do = _to_do(result["reason"], store.ever_normal(rule.id))
    return Status(
        state, word, result["reason"], to_do,
        state != NORMAL or bool(other_kind) or not auto_on, next_check, checked=result["checked"] if state == NORMAL else "",
        note=not_judged or overdue, waiting=waiting, last_check=last_check,
        result_id=result["id"], false_alarm=bool(result["false_alarm_at"]), other_kind=other_kind)


def _nothing_or_turn_on(auto_on):
    return "없음" if auto_on else "자동 점검을 켜세요."


NO_FILE_TO_DO = "봇이 실행됐는지 확인하세요."
# (what a reason says, in the words of now and of older versions, what to do). One reason can have several causes.
_CANNOT_TELL = (
    (("마감 시각에 점검하지 못했습니다", "마감 때 점검하지 못함"),
     "그 시각에 PC가 켜져 있었는지 확인하고, 파일을 직접 열어 보세요."),
    (("폴더를 열 수 없",), "폴더가 그대로 있는지, 드라이브나 네트워크가 연결됐는지 확인하세요."),
    (("원본 파일",), "원본 파일을 직접 열어 확인하세요. 위치나 시트가 바뀌었으면 \"수정\"에서 다시 선택하세요."),
    (("사용 중인 파일", "저장하는 중", "잠그고 있음", "바뀌는 중"),
     "파일을 사용 중인 프로그램을 닫고, 봇이 아직 저장하고 있는지 확인하세요."),
    (("내려받지 않은",), "탐색기에서 파일을 이 PC에 내려받으세요."),
    (("깨진 글자",), "탐색기에서 파일 이름을 바꾸세요. 봇이 만든 이름이면 봇의 설정을 고치세요."),
    (("50MB",), "파일을 직접 열어 확인하세요. 50MB가 넘는 파일은 내용을 점검하지 못합니다."),
    (("압축을 풀면",), "파일을 직접 열어 확인하세요. 압축을 풀면 너무 커지는 파일은 내용을 점검하지 못합니다."),
    (("점검 중 오류",), "파일을 직접 열어 확인하세요. 계속되면 \"수정\"에서 조건을 확인하세요."),
    (("열 수 없", "읽을 수 없", "깨짐", "손상", "끊겨", "잘려", "닫히지 않"),
     "파일을 직접 열어 확인하세요. 열리지 않으면 봇에서 다시 생성하세요."),
)
_CAUSES = (
    (("빈 파일입니다", "내용이 없습니다", "비어 있음", "내용이 없음"),
     "봇은 실행됐지만 내용이 없습니다. 봇의 실행 기록에서 오류를 확인하세요."),
    (("행보다 적습니다", "필수 열이 없습니다", "시트가 없", "행뿐임", "있어야 할 열이 없음"),
     "파일을 열어 빠진 행이나 열을 확인하세요."),
    (("잘린 것으로",), "파일을 열어 글자가 잘린 칸을 확인하세요."),
    (("필수 단어가 없습니다", "있어야 할 단어가 없음"), "파일을 열어 빠진 내용을 확인하세요."),
    (("AI 봇 오류 문구가 있습니다",),
     "파일을 열어 찾은 글자를 확인하세요. 결과에 원래 들어가는 글자이면 \"수정\"에서 \"AI 봇 오류 문구 점검\"을 끄고, "
     "아니면 봇의 실행 기록을 확인하세요."),
    (("금지 단어가 있습니다", "있으면 안 되는 단어가 있음"), "파일을 열어 금지 단어가 있는 부분을 확인하세요."),
)


def _without_files(reason):
    """The reason without the names of files, which are no cause. A name ends with an extension and ": "."""
    kept, begin = "", 0
    while (colon := reason.find(":", begin)) >= 0:
        _, dot, extension = reason[begin:colon].rpartition(".")
        if dot and re.fullmatch(r"\w+", extension) and reason[colon + 1:colon + 2] == " ":
            begin = colon + 2
        else:
            kept, begin = kept + reason[begin:colon + 1], colon + 1
    return kept + reason[begin:]


def _to_do(reason, ever_normal=True):
    """What to do about a problem or an open question, by its cause."""
    if reason.endswith(_SAME):
        return "봇이 이전 결과를 다시 저장했는지 확인하세요. 내용이 같아도 되는 파일이면 \"수정\"에서 허용하세요."
    about = _without_files(reason)
    for signs, to_do in _CANNOT_TELL:
        if any(sign in about for sign in signs):
            return to_do
    to_dos = [to_do for signs, to_do in _CAUSES if any(sign in about for sign in signs)]
    if "찾은 글자: " not in about:  # 0.1.0 did not name what it had found
        to_dos = [t.replace("찾은 글자를", ", ".join(DEFAULT_BANNED) + " 중 어떤 글자가 있는지") for t in to_dos]
    if to_dos:
        return " ".join(to_dos)
    return NO_FILE_TO_DO + (
        "" if ever_normal else " 반복해서 생성되는 파일이 아니면 \"수정\"에서 다른 파일을 선택하세요.")


def list_summary(store, statuses, now):
    last = store.get("last_check")
    states = [s.state for s in statuses]
    counts = ", ".join(f"{name} {states.count(state)}" for state, name in (
        (PROBLEM, PROBLEM), (UNKNOWN, UNKNOWN), (NORMAL, NORMAL), (None, "첫 마감 전")) if state in states)
    checked = "마지막 점검: " + (when(datetime.fromisoformat(last), now) if last else "없음")
    return f"{counts}    {checked}" if counts else checked
