"""Decides whether each rule's result really arrived. No window, no scheduling, no network."""

import math
import os
import time
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

import files
import names
from files import Busy, MissingSheet, Unreadable
from store import DEFAULT_BANNED, Rule

NORMAL, PROBLEM, UNKNOWN = "정상", "문제 있음", "확인 불가"
SETTLE_SECONDS = 10
RETRY_LIMIT = timedelta(minutes=10)
# The checker runs every 5 minutes; past this gap it counts as stopped and a deadline as missed.
STALL_AFTER = timedelta(minutes=15)
# The last moment for what a check left open: it began in time, may take 15 minutes, and the next one waits for its turn.
LAST_CHANCE = STALL_AFTER + timedelta(minutes=21)
# Windows stops a check after 15 minutes. After so many seconds second looks open no more files; the next check looks again.
SECOND_LOOKS_FOR = 5 * 60
TELL_AFTER = 5 * 60  # seconds that a problem found by a second look may wait for the others before it is notified
# So many seconds may go by with notifications of single first verdicts. The others are told together: a notification can
# take eight seconds, and second looks have to come soon after the deadline.
TELL_EACH_FOR = 30
# After so many seconds a check whose notifications took time leaves the first looks that can wait to the next one, so
# that it is through, and has said what it found, before Windows stops it. A single file may still take longer than that:
# after so many seconds little is left unsaid when the next file is opened, and what was not reached counts as left open.
FIRST_LOOKS_FOR = 13 * 60
MAY_BE_STOPPED = 5 * 60
# A file this soon after a deadline is that deadline's late result, not an early one for the next.
LATE_RESULT = timedelta(hours=3)
DAY_NAMES = "월화수목금토일"
# How the texts kept with store.set_waiting begin. flow.py tells them apart by these.
NO_FILE_YET, AT_DEADLINE, AGAIN = "아직 새 파일이 없습니다.", "마감에 맞춰 점검합니다.", "마감이 지나 다시 점검하고 있습니다."
NO_FOLDER = "폴더를 열 수 없습니다. 폴더가 없거나 권한이 없습니다."


class Clock:
    now = staticmethod(datetime.now)
    monotonic = staticmethod(time.monotonic)  # for how long something takes: it does not jump
    sleep = staticmethod(time.sleep)


@dataclass
class Verdict:
    outcome: str  # pass | fail | unknown | busy | same (content that is not new) | older or gone (_second_verdict)
    reason: str
    checked: list = field(default_factory=list)
    file: str | None = None
    rows: int | None = None
    sha: str | None = None
    banned_found: list = field(default_factory=list)
    late: bool = False
    modified: datetime | None = None
    broken: bool = False  # unknown, because the file itself is damaged
    final: bool = False  # unknown, and looking again cannot change that


def when(moment, now):
    clock = f"{moment:%H:%M}"
    return clock if moment.date() == now.date() else f"{date_text(moment)} {clock}"


def date_text(moment):
    return f"{moment.month}월 {moment.day}일 ({DAY_NAMES[moment.weekday()]})"


# --- schedule --------------------------------------------------------------

def next_deadline(rule, after):
    hour, minute = map(int, rule.time.split(":"))
    day = after.replace(hour=hour, minute=minute, second=0, microsecond=0)
    while day <= after or day.weekday() not in rule.days:
        day += timedelta(days=1)
    return day


def _previous_deadline(rule, deadline):
    day = deadline - timedelta(days=1)
    while day.weekday() not in rule.days:
        day -= timedelta(days=1)
    return day


def _interval_start(rule, previous, deadline):
    if rule.hours:
        return max(previous, deadline - timedelta(hours=rule.hours))
    # The gap is shorter than LATE_RESULT only right after a schedule edit.
    return previous + LATE_RESULT if previous + LATE_RESULT < deadline else previous


def _start(rule, previous, deadline):
    if previous:
        return _interval_start(rule, previous, deadline)
    start = rule.created_at  # the first interval of a new rule
    if rule.hours:
        start = max(start, deadline - timedelta(hours=rule.hours))
    return start


def window(rule, last_deadline):
    """(start, deadline) of the next deadline that has no result yet."""
    skipped = datetime.fromisoformat(rule.skipped) if rule.skipped else None
    previous = max(filter(None, (last_deadline, skipped)), default=None)
    deadline = next_deadline(rule, max(previous or rule.created_at, rule.schedule_from))
    return _start(rule, previous, deadline), deadline


def looks_late(rule, modified):
    """True if the example file was made within a few hours after the deadline time."""
    hour, minute = map(int, rule.time.split(":"))
    deadline = modified.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if deadline >= modified:
        deadline -= timedelta(days=1)
    return modified - deadline <= LATE_RESULT


# --- content ---------------------------------------------------------------

def split_banned(banned):
    """(True if every word that bots leave by mistake is among them, the other words)."""
    if set(DEFAULT_BANNED) <= set(banned):
        return True, [w for w in banned if w not in DEFAULT_BANNED]
    return False, list(banned)


class _SourceChanged(Unreadable):
    pass


def _source_rows(rule, until=None):
    try:
        data, stat = files.read_bytes(rule.source)
        if until and _mtime(stat) > until:
            raise _SourceChanged("원본 파일이 마감 후에 수정되어 행 수를 비교하지 못했습니다.")
        rows = files.parse(data, files.kind_of(rule.source), rule.source_sheet).rows
    except Busy as e:
        raise Busy(f"원본 파일을 확인하지 못했습니다. {e}") from None
    except _SourceChanged:
        raise
    except Unreadable as e:
        raise Unreadable(f"원본 파일을 확인하지 못했습니다. {e}") from None
    except MissingSheet as e:
        raise Unreadable(f"원본 파일에 '{e}' 시트가 없습니다.") from None
    if rows is None:
        raise Unreadable("원본 파일이 CSV나 엑셀이 아닙니다.")
    return rows


def check_content(rule, data, source_until=None):
    """Apply the content conditions to file bytes. Raises Busy or Unreadable when no verdict is possible.
    A source changed after source_until is not compared with: how it was at that moment is not known."""
    verdict = Verdict("pass", "")
    problems, checked = [], verdict.checked

    def fail():
        verdict.outcome, verdict.reason = "fail", " ".join(problems)
        return verdict

    if rule.check_nonempty:
        checked.append("빈 파일 아님")
        if not data:
            problems.append("빈 파일입니다(0바이트).")
            return fail()
        if not data.strip(b" \t\r\n\0"):
            problems.append("공백만 있고 내용이 없습니다.")
            return fail()
    if rule.opaque:
        return verdict

    try:
        content = files.parse(data, rule.kind, rule.sheet)
    except MissingSheet as e:
        problems.append(f"'{e}' 시트가 없습니다.")
        return fail()

    if rule.check_nonempty and files.is_blank(content.text):
        problems.append("공백만 있고 내용이 없습니다.")
        return fail()

    if content.rows is not None:
        verdict.rows = content.rows
        if rule.check_nonempty and content.rows == 0:
            problems.append("머리글만 있고 내용이 없습니다.")
        checked.append("글자 수 한도로 잘린 칸 없음")
        if content.cut_cell:
            problems.append("엑셀 한 칸의 최대 글자 수(32,767자)와 같은 칸이 있어 내용이 잘린 것으로 보입니다.")
        if rule.min_rows:
            checked.append(f"최소 {rule.min_rows:,}행")
            if content.rows < rule.min_rows:
                problems.append(f"{content.rows:,}행으로 최소 {rule.min_rows:,}행보다 적습니다.")
        if rule.columns:
            checked.append("필수 열 " + ", ".join(rule.columns))
            missing = [c for c in rule.columns if files.norm(c.strip()) not in content.header]
            if missing:
                problems.append("필수 열이 없습니다. 없는 열: " + ", ".join(missing) + ".")

    text = files.norm(content.text)
    if rule.words:
        checked.append("필수 단어 " + ", ".join(rule.words))
        missing = [w for w in rule.words if files.norm(w) not in text]
        if missing:
            problems.append("필수 단어가 없습니다. 없는 단어: " + ", ".join(missing) + ".")
    if rule.banned:
        bot_errors, own = split_banned(rule.banned)
        checked += [f"AI 봇 오류 문구({', '.join(DEFAULT_BANNED)}) 없음"] * bot_errors + ["금지 단어 없음"] * bool(own)
        verdict.banned_found = [w for w in rule.banned if files.norm(w) in text]
        own = [w for w in own if w in verdict.banned_found]
        left_by_bots = [w for w in verdict.banned_found if w not in own]
        if left_by_bots:
            problems.append("AI 봇 오류 문구가 있습니다. 찾은 글자: " + ", ".join(left_by_bots) + ".")
        if own:
            problems.append("금지 단어가 있습니다. 찾은 단어: " + ", ".join(own) + ".")

    if rule.source and content.rows is not None:
        checked.append("원본 행 수 이상")
        try:
            expected = _source_rows(rule, source_until)
        except (Busy, Unreadable):
            if problems:  # already certain, with or without the source
                return fail()
            raise
        if content.rows < expected:
            problems.append(f"결과가 {content.rows:,}행으로 원본 {expected:,}행보다 적습니다.")

    return fail() if problems else verdict


# --- one deadline ----------------------------------------------------------

def _mtime(stat):
    return datetime.fromtimestamp(stat[1] / 1e9)


def _not_new(rule, known):
    return known if rule.check_new and not rule.allow_same else {}


def _is_same(data, sha):
    """Whether this content has this fingerprint, in whichever way the rule read the file then."""
    try:
        return sha in (files.fingerprint(data, kind) for kind in ("file", "excel"))
    except Unreadable:  # too large when unpacked; what has a fingerprint was not
        return False


def _judge(rule, name, stat, before, deadline, known, passed=None, source_until=None):
    """The verdict on one file. known: the content that is not new. passed: a fingerprint, from before the rule was
    perhaps edited to read the file in another way. source_until: see check_content."""
    if before.get(name) != stat:
        return Verdict("busy", f"{name}: 파일을 저장하는 중입니다.", file=name)
    try:
        data, stat_now = files.read_bytes(os.path.join(rule.folder, name))
        if stat_now != stat:
            raise Busy("파일을 저장하는 중입니다.")
        sha = files.fingerprint(data, rule.kind)
        if sha in known or passed and _is_same(data, passed):
            return Verdict("same", "", file=name, sha=sha)
        verdict = check_content(rule, data, source_until)
    except Busy as e:
        return Verdict("busy", f"{name}: {e}", file=name)
    except Unreadable as e:
        return Verdict("unknown", f"{name}: {e}", file=name, broken=isinstance(e, files.Broken),
                       final=isinstance(e, _SourceChanged))
    verdict.file, verdict.sha, verdict.modified = name, sha, _mtime(stat)
    if verdict.outcome == "pass":
        rows = "" if verdict.rows is None else f", {verdict.rows:,}행"
        verdict.reason = f"{when(verdict.modified, deadline)} 수정{rows}: {name}"
        if rule.check_new:
            verdict.checked.insert(0, "새 파일" + (" (같은 내용 허용)" if rule.allow_same else ""))
        if rule.opaque:
            verdict.checked.append("내용 점검 안 함")
            if rule.kind != "file":  # never meant: the example could not be read when it became a table
                verdict.reason += ". 표의 내용은 점검하지 않았습니다. \"수정\"에서 예시 파일을 다시 선택하세요"
    else:
        verdict.reason = f"{name}: {verdict.reason}"
    return verdict


def evaluate(rule, start, deadline, now, before, known):
    """Judge the newest new result in (start, deadline]. before is the snapshot taken 10 seconds ago."""
    try:
        current = files.snapshot(rule.folder, rule.pattern)
    except OSError:
        return Verdict("unknown", NO_FOLDER)

    newest_first = sorted(current, key=lambda n: current[n][1], reverse=True)
    still_moving = stale = None
    for name in newest_first:
        modified = _mtime(current[name])
        if rule.check_new and modified <= start:
            break
        if rule.check_new and modified > deadline:
            if now <= deadline + STALL_AFTER and before.get(name) != current[name]:
                still_moving = name
            continue
        verdict = _judge(rule, name, current[name], before, deadline, _not_new(rule, known))
        if verdict.outcome != "same":
            return verdict
        stale = stale or (name, *known[verdict.sha])

    if still_moving:
        return Verdict("busy", f"{still_moving}: 파일을 저장하는 중입니다.", file=still_moving)
    if newest_first and not stale:
        # A writer holding the newest file may be replacing it without the time showing yet.
        try:
            files.open_shared(os.path.join(rule.folder, newest_first[0])).close()
        except Busy as e:
            return Verdict("busy", f"{newest_first[0]}: {e}", file=newest_first[0])
        except Unreadable:
            pass
    missing = f"{deadline:%H:%M}까지 새 파일이 생성되지 않았습니다." if now >= deadline else NO_FILE_YET
    if not rule.check_new:
        return Verdict("fail", "이름 조건에 맞는 파일이 없습니다.")
    if stale:
        name, old_name, accepted_at = stale
        if name == old_name:
            why = f"{name}: 수정 시각만 바뀌고 내용은 이전과 같습니다."
        elif accepted_at and accepted_at == max(at for _, at in known.values() if at):
            why = f"{name}: 직전 결과({old_name})와 내용이 같습니다."
        else:
            why = f"{name}: 이전 파일({old_name})과 내용이 같습니다."
        return Verdict("fail", f"{missing} {why}", file=name)
    if newest_first:
        times = [t for t in (_mtime(current[n]) for n in newest_first) if t <= deadline]
        detail = f"최근 파일: {when(times[0], deadline)}" if times else "마감 후에 수정된 파일만 있습니다."
        return Verdict("fail", f"{missing} {detail}")
    return Verdict("fail", f"{missing} 이름 조건에 맞는 파일이 없습니다.")


# --- one run ---------------------------------------------------------------

def _snapshot_or_empty(rule):
    try:
        return files.snapshot(rule.folder, rule.pattern)
    except OSError:
        return {}


def _last_deadline(store, rule):
    last = store.last_result(rule.id)
    return last["deadline"] if last else None


def shown_result(store, rule, now):
    """The result that the list is about: the latest. But where the interval is set by the user, the next deadline can
    pass right after one that failed, and must not hide that failure for the time in which others get theirs late."""
    last = store.last_result(rule.id)
    if rule.hours and last and last["deadline"] > now:
        due = store.last_result(rule.id, now)
        if due and due["state"] == PROBLEM and not due["false_alarm_at"] and now <= due["deadline"] + LATE_RESULT:
            return due
    return last


def run_check(store, clock=Clock, notify=None, scheduled=False):
    """Check every rule once. Returns [(rule, state, reason)] recorded by this run."""
    now, seen = clock.now(), store.get("last_check")
    due = {}
    for rule in store.rules():
        last = store.last_result(rule.id)
        if (window(rule, last and last["deadline"])[0] <= now or _may_be_late(rule, last, now)
                or _passed_early(store, rule, now, seen)):
            due[rule.id] = (rule, _snapshot_or_empty(rule))
    if any(before for _, before in due.values()):
        clock.sleep(SETTLE_SECONDS)
        now = clock.now()

    recorded, told, told_at, telling, marked = [], 0, clock.monotonic(), 0, False
    began, until, spent = told_at, told_at + SECOND_LOOKS_FOR, 0

    def tell():
        """Notify of what was recorded since the last time. Windows may end a check that takes too long, and what is
        recorded is not judged, and so not said, again."""
        nonlocal told, told_at, telling
        new, told, told_at = recorded[told:], len(recorded), clock.monotonic()
        _problem_notice(store, notify, now, [(rule, reason) for rule, state, reason in new if state == PROBLEM])
        _unknown_notice(store, notify, now, [(rule, reason) for rule, state, reason in new if state == UNKNOWN])
        telling = clock.monotonic() - told_at

    firsts, seconds = [], []
    for rule, before in due.values():
        (seconds if _passed_early(store, rule, now, seen) else firsts).append((rule, before))
    for group in firsts, seconds:  # in this order: a second look has a verdict already
        tell()
        for rule, before in group:
            took = clock.monotonic() - began
            if took > MAY_BE_STOPPED and not marked:  # if it is stopped, the next one has to know how far this one was
                marked = True
                store.set("last_check", (now + timedelta(seconds=MAY_BE_STOPPED)).isoformat())
            if (group is firsts and spent >= 1 and took > FIRST_LOOKS_FOR
                    and now - window(rule, _last_deadline(store, rule))[1] <= STALL_AFTER):
                continue
            if group is firsts and spent < TELL_EACH_FOR:
                tell()
                spent += telling
            elif clock.monotonic() - told_at > (4 * telling if group is firsts and took > MAY_BE_STOPPED else TELL_AFTER):
                tell()
            if store.rule(rule.id) != rule:  # deleted or edited during the wait, a notification or another rule
                continue
            recorded += _settle(store, rule, before, now, clock, until, spent, seen)
    store.set("last_check", now.isoformat())
    tell()
    if scheduled:
        _alive_notice(store, notify, now)
    return recorded


def _problem_notice(store, notify, now, problems):
    if not problems:
        return
    title = f"문제 있음: {problems[0][0].name}" + (f" 외 {len(problems) - 1}건" if len(problems) > 1 else "")
    # A single problem has its name in the title already.
    lines = [f"{r.name}: {reason}" for r, reason in problems] if len(problems) > 1 else [problems[0][1]]
    _notify(store, notify, now, title, "\n".join(lines))


def _unknown_notice(store, notify, now, unknown):
    """One notification, however many deadlines passed while the computer was off."""
    if not unknown:
        return
    times = {}
    for rule, reason in unknown:
        times[rule.id, rule.name, reason] = times.get((rule.id, rule.name, reason), 0) + 1
    names = {rule.id: rule.name for rule, _ in unknown}
    lines = [(f"{name}: " if len(names) > 1 else "") + reason + (f" (마감 {n}건)" if n > 1 else "")
             for (_, name, reason), n in times.items()]
    title = f"확인 불가: {unknown[0][0].name}" + (f" 외 {len(names) - 1}건" if len(names) > 1 else "")
    _notify(store, notify, now, title, "\n".join(lines))


def _settle(store, rule, before, now, clock=Clock, until=math.inf, spent=0, seen=None):
    """Record every deadline that can be decided now, oldest first. A second look opens no more files after until, a
    moment of clock.monotonic; the next deadline does not wait for it. spent: seconds that do not count for its limits.
    seen: when the check before this one ran."""
    recorded = []
    early = _passed_early(store, rule, now, seen)
    reason = _look_again(store, rule, early, before, now, clock, until, spent) if early else ""
    last = store.last_result(rule.id)
    if _may_be_late(rule, last, now):
        with_late = _note_late(store, rule, last, before, now)
        reason = reason and with_late
    if reason:
        recorded.append((rule, PROBLEM, reason))
    while True:
        start, deadline = window(rule, _last_deadline(store, rule))
        if start > now:
            store.set_waiting(rule.id, "", now)
            return recorded
        if not rule.check_new and now < deadline:
            # Without the "new" condition any old file would pass right away, so wait for the deadline.
            store.set_waiting(rule.id, AT_DEADLINE, now)
            return recorded
        try:
            verdict = evaluate(rule, start, deadline, now, before, store.known(rule.id))
        except Exception as e:  # one broken rule must not stop the others, and must never look normal
            store.log(now, rule.id, "점검 오류", repr(e))
            verdict = Verdict("busy", "점검 중 오류가 발생하여 판정하지 못했습니다.")

        state = {"pass": NORMAL, "fail": PROBLEM, "unknown": UNKNOWN}.get(verdict.outcome)
        if now < deadline:
            if state != NORMAL:
                store.set_waiting(rule.id, verdict.reason, now)
                return recorded
        elif now - deadline > (LAST_CHANCE if _left_open(deadline, now, seen) else STALL_AFTER):
            if state == NORMAL:
                verdict.late = True
            else:
                state = UNKNOWN
                verdict = replace(verdict, reason="마감 시각에 점검하지 못했습니다.", checked=[])
        elif verdict.outcome == "busy":
            if now - deadline < RETRY_LIMIT:
                store.set_waiting(rule.id, f"{AGAIN} {verdict.reason}", now)
                return recorded
            state = UNKNOWN
            verdict.reason = f"마감 10분 후까지 판정하지 못했습니다. {verdict.reason}"

        if store.add_result(rule.id, deadline, state, verdict, now):
            last = store.last_result(rule.id)
            reason = verdict.reason
            if _may_be_late(rule, last, now):
                reason = _note_late(store, rule, last, before, now)
            recorded.append((rule, state, reason))


def _left_open(deadline, now, seen):
    """Whether the check before, seen, came soon enough after this deadline. If something is undecided nevertheless, it did not get
    through with it, and the next check, which may have been skipped meanwhile, has to."""
    return bool(seen) and deadline <= datetime.fromisoformat(seen) <= min(now, deadline + STALL_AFTER)


def _passed_early(store, rule, now, seen=None):
    """The result that passed before its deadline and is due for one more look, or None."""
    last = store.last_result(rule.id, now)
    if last is None or last["state"] != NORMAL or last["checked_at"] >= last["deadline"]:
        return None
    deadline, looked_at = last["deadline"], store.second_look_at(rule.id)
    if looked_at and looked_at >= deadline:  # later: the clock went back
        return None
    if now - deadline > STALL_AFTER and not _left_open(deadline, now, seen):
        return None
    if f"{deadline:%H:%M}" != rule.time or deadline.weekday() not in rule.days:
        return None  # an edit moved this deadline
    if rule.baseline_at and datetime.fromisoformat(rule.baseline_at) > last["checked_at"]:
        return None  # an edit moved the rule to other files; where the old one is was not kept
    return last


class _OutOfTime(Exception):
    pass


def _second_verdict(store, rule, last, before, clock, until):
    """(verdict, True if looking again in a few minutes may say more) on a result that had passed. Raises _OutOfTime when
    there are files left that may have to do with it: half of them prove nothing."""
    if clock.monotonic() > until:
        raise _OutOfTime
    deadline = last["deadline"]
    earlier = store.last_result(rule.id, deadline - timedelta(seconds=1))
    skipped = datetime.fromisoformat(rule.skipped) if rule.skipped else deadline
    start = _start(rule, max((d for d in (earlier and earlier["deadline"], skipped) if d and d < deadline), default=None),
                   deadline)
    known = store.known(rule.id)
    known.pop(last["sha"], None)  # under another name it is still this result
    known.pop(store.last_result(rule.id)["sha"], None)  # that of the next deadline, if it passed first, is no older one
    try:
        current = files.snapshot(rule.folder, rule.pattern)
    except OSError:
        return Verdict("unknown", NO_FOLDER), True
    same_name = {os.path.normcase(name): name for name in [*before, *current]}
    accepted = same_name.get(os.path.normcase(last["file"]))
    if accepted in current:
        found = _judge(rule, accepted, current[accepted], before, deadline, {}, last["sha"], deadline)
        if found.outcome in ("same", "busy"):  # while it is busy its content, which may be the same, is not known
            return found, found.outcome == "busy"
        if _mtime(current[accepted]) > deadline:
            return Verdict("unknown", f"{accepted}: 마감 후에 수정된 파일입니다."), False
        if found.outcome == "pass" and (found.modified <= start or found.sha in _not_new(rule, known)):
            return replace(found, outcome="older"), False  # to accept it would make it an old one tomorrow
        if found.outcome != "fail" and not found.broken:
            return found, found.outcome != "pass" and not found.final
    elif accepted:  # there ten seconds ago: perhaps about to be replaced
        return Verdict("busy", f"{accepted}: 파일이 없어졌습니다."), True
    else:
        found = Verdict("gone", "")

    unsure = False
    for name in sorted(current, key=lambda n: current[n][1], reverse=True):
        if name != accepted and start < _mtime(current[name]) <= deadline:
            if clock.monotonic() > until:
                raise _OutOfTime
            other = _judge(rule, name, current[name], before, deadline, _not_new(rule, known), source_until=deadline)
            if other.outcome == "pass" or other.final:
                return other, False
            unsure = unsure or other.outcome in ("busy", "unknown") and not other.broken
    return found, unsure


def _look_again(store, rule, last, before, now, clock, until, spent):
    """Look once more, just after the deadline, at a file that passed before it. Returns the reason of a new problem."""
    try:
        found, again = _second_verdict(store, rule, last, before, clock, until + spent)
    except _OutOfTime:
        # Without the notifications it might not be over yet: then the next check has another go.
        if (now if spent else clock.now()) - last["deadline"] >= RETRY_LIMIT:
            store.second_look(last, now, NORMAL, f"{last['reason']}. 마감 때 다시 점검하지 못했습니다."
                                                 " 점검할 파일이 많아 시간이 모자랐습니다.")
        return ""
    except Exception as e:
        store.log(now, rule.id, "점검 오류", repr(e))
        found, again = Verdict("busy", "점검 중 오류가 발생하여 판정하지 못했습니다."), True
    if again and now - last["deadline"] < RETRY_LIMIT:
        return ""
    if found.outcome == "same":
        store.second_look(last, now, NORMAL, last["reason"])
    elif found.outcome == "pass":
        store.second_look(last, now, NORMAL, found.reason, found)
    elif found.outcome == "gone":
        store.second_look(last, now, NORMAL, f"{last['reason']}. 마감 때 다시 점검했을 때는 파일이 없었습니다.")
    elif found.outcome == "older":
        store.second_look(last, now, NORMAL, f"{last['reason']}. 마감 때 다시 점검했을 때는 이전 파일로 바뀌어 있었습니다.")
    elif found.outcome == "fail" or found.broken:
        reason = f"{found.reason} 마감 전 점검에서는 정상이었습니다."
        if store.second_look(last, now, PROBLEM, reason, found):
            return reason
    else:
        store.second_look(last, now, NORMAL, f"{last['reason']}. 마감 때 다시 점검하지 못했습니다. {found.reason}")
    return ""


def _may_be_late(rule, last, now):
    """A problem just past its deadline may still get its result late (not for a user-set interval)."""
    return (
        last is not None and last["state"] == PROBLEM and last["late_file"] is None
        and rule.check_new and not rule.hours
        and last["deadline"] < now <= last["deadline"] + LATE_RESULT + STALL_AFTER)


def _note_late(store, rule, last, before, now):
    """Add "came late" to the reason of a problem. The state stays a problem. Returns the reason."""
    known = store.known(rule.id)
    known.pop(last["sha"], None)  # what had passed before it was damaged counts when it comes again
    try:
        found = evaluate(rule, last["deadline"], last["deadline"] + LATE_RESULT, now, before, known)
    except Exception as e:
        store.log(now, rule.id, "점검 오류", repr(e))
        return last["reason"]
    if found.outcome != "pass":
        return last["reason"]
    so_far = last["reason"].rstrip(".")  # reasons saved by older versions have no full stop
    reason = f"{so_far}. 늦게 생성됐습니다. 수정 시각: {when(found.modified, last['deadline'])}, 파일: {found.file}"
    store.note_late(last["id"], rule.id, reason, found, now)
    return reason


def _alive_notice(store, notify, now):
    if f"{now:%H:%M}" < store.get("alive_time", "18:00") or store.get("alive_sent") == str(now.date()):
        return
    states, odd = [], 0
    for rule in store.rules():
        last = shown_result(store, rule, now)
        if last and last["state"] == NORMAL and names.is_another_kind(rule, last["file"]):
            odd += 1  # counted on its own, not as normal
        else:
            states.append(last and last["state"])
    if not states and not odd:
        return
    text = f"점검 중: 정상 {states.count(NORMAL)}" + (f", 파일 이름 확인 {odd}" if odd else "") + (
        f", 문제 {states.count(PROBLEM)}, 확인 불가 {states.count(UNKNOWN)}")
    if None in states:
        text += f" (첫 마감 전 {states.count(None)})"
    store.set("alive_sent", str(now.date()))
    _notify(store, notify, now, "결과 확인 도구", text)


def _notify(store, notify, now, title, text):
    if notify is None:
        return
    try:
        notify(title, text)
    except Exception as e:  # Windows may refuse; the list screen is the record of truth
        store.log(now, None, "알림 실패", repr(e))


# --- saving rules ----------------------------------------------------------

def fingerprint_existing(rule):
    """[(sha, name)] of files that already match, so they never count as new."""
    found = []
    for name in _snapshot_or_empty(rule):
        try:
            data, _ = files.read_bytes(os.path.join(rule.folder, name))
            found.append((files.fingerprint(data, rule.kind), name))
        except (Busy, Unreadable):
            continue
    return found


@dataclass
class Plan:
    """How a rule is about to be saved."""
    rule: Rule
    take_baseline: bool
    deadline: datetime | None = None  # set, with the two below, when this deadline's result is already out
    file: str = ""
    modified: datetime | None = None


def plan_save(store, rule, now):
    """Fill in the bookkeeping of a new or edited rule, and see whether this deadline's result is already out."""
    old = store.rule(rule.id) if rule.id else None
    moved = old is None or (old.folder, old.pattern) != (rule.folder, rule.pattern)
    rescheduled = old is not None and (old.days, old.time) != (rule.days, rule.time)
    last = _last_deadline(store, rule) if old else None
    rule = replace(rule, created_at=rule.created_at or now, schedule_from=rule.schedule_from or now)
    if rescheduled:
        confirmed_today = last and last > now
        rule.schedule_from = last.replace(hour=23, minute=59) if confirmed_today else now
    if moved:
        rule.baseline_at = now.isoformat()
    plan = Plan(rule, moved)
    if not (moved or rescheduled or old.hours != rule.hours or old.check_new != rule.check_new):
        return plan

    if rule.skipped and datetime.fromisoformat(rule.skipped) > now:
        rule.skipped = ""  # decided for the old schedule; decide again
    if not rule.check_new:
        return plan
    deadline = next_deadline(rule, max(now, last or now, rule.schedule_from))
    start = _interval_start(rule, _previous_deadline(rule, deadline), deadline)
    known_until = datetime.fromisoformat(rule.baseline_at) if rule.baseline_at else rule.created_at
    already = [(modified, name) for name, stat in _snapshot_or_empty(rule).items()
               if start < (modified := _mtime(stat)) <= known_until]
    if already:
        plan.deadline, (plan.modified, plan.file) = deadline, max(already)
    return plan


def save_rule(store, rule, now, skip_deadline=None):
    """Save a rule. skip_deadline is the deadline the user chose not to judge, because its result is already out."""
    plan = plan_save(store, rule, now)
    if skip_deadline:
        plan.rule.skipped = skip_deadline.isoformat()
    baseline = fingerprint_existing(plan.rule) if plan.take_baseline else []
    return store.save_rule(plan.rule, now, baseline)


def test_example(rule):
    """The "try it now" step: content conditions only, never whether the file is new."""
    try:
        data, _ = files.read_bytes(rule.example)
        verdict = check_content(rule, data)
    except (Busy, Unreadable) as e:
        return Verdict("unknown", str(e))
    if verdict.outcome == "pass":
        rows = "" if verdict.rows is None else f"{verdict.rows:,}행입니다. "
        verdict.reason = f"{rows}설정한 내용 조건을 모두 충족합니다."
        if rule.opaque:
            verdict.reason = "빈 파일이 아닙니다. 내용은 점검할 수 없는 형식입니다."
    return verdict


def is_stalled(store, now):
    seen = [datetime.fromisoformat(t) for t in (store.get("last_check"), store.get("auto_since")) if t]
    return bool(seen) and now - max(seen) > STALL_AFTER
