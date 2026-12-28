"""The one-line answers the window gives on top of flow.py. No window code and no verdicts."""

import os
from datetime import datetime
from statistics import median

import engine
import files
import flow
import names
import words as W
from engine import NORMAL, PROBLEM, UNKNOWN, when

RECENT = 4
SHOWN = 5


def day_when(moment, now):
    name = {0: W.TODAY, -1: W.YESTERDAY, 1: W.TOMORROW}.get((moment.date() - now.date()).days)
    return f"{name} {moment:%H:%M}" if name else when(moment, now)


# --- the list --------------------------------------------------------------

GROUPS = ("look", "early", "odd", "marked", "waiting", "normal")  # from the top of the list
ASKING = ("early", "odd")  # what is looked through when nothing is confirmed


def group(status):
    """Where the list puts a rule: look (confirmed), early (not confirmed yet), odd (normal, but perhaps the file of
    another bot), marked, waiting or normal."""
    if status.phase:
        return "early" if status.phase == flow.EARLY else "waiting"
    if status.state in (PROBLEM, UNKNOWN):
        return "marked" if status.false_alarm else "look"
    if status.other_kind:
        return "odd"
    return "normal" if status.state == NORMAL else "waiting"


def in_order(items):
    """The rules as the list shows them. items: [(rule, status, next deadline)] in the order in which they were made."""
    return sorted(items, key=lambda item: (GROUPS.index(name := group(item[1])),
                                           name == "look" and item[1].state == UNKNOWN))


def _without_name(rule, reason):
    """The reason without the file name before it, but only where that certainly is one."""
    name, colon, rest = reason.partition(": ")
    is_name = colon and ". " not in name and os.path.splitext(name)[1] and files.pattern_regex(rule.pattern).fullmatch(
        files.norm(name))
    return rest if is_name else reason


def result_texts(rule, status, due, now, auto_on):
    """(what the list says about a rule on one line, the same with nothing left out to be read aloud)"""
    kind, reason = group(status), status.reason
    if kind in ("waiting", "normal"):
        if status.phase:
            pass
        elif status.state is None and status.waiting:
            reason = status.waiting
        elif status.state is None and not status.note and auto_on and not rule.skipped:
            reason = W.DUE.format(when=day_when(due, now))
        return reason.replace("\n", " "), reason
    if kind == "odd":
        text = f"{W.OTHER_KIND}: {W.OTHER_KIND_FILE.format(file=status.other_kind)}"
        return text, text
    frame = {"early": W.EARLY + ": {reason}", "marked": W.MARKED_ROW}.get(kind, "{reason}")
    return tuple(frame.format(reason=text) for text in (_without_name(rule, reason).replace("\n", " "), reason))


def headline(statuses, state, last_check, first_due, now):
    """(title, detail) that answer "is everything all right?". first_due is the earliest deadline to come."""
    if not statuses:
        return W.NO_RULES, ""
    if state == "off" and not last_check:
        return W.NEVER, W.NEVER_DETAIL
    groups = [group(s) for s in statuses]
    look, early, odd, marked, waiting, normal = map(groups.count, GROUPS)

    def counts():
        return ", ".join(W.COUNT.format(name=name, n=n) for name, n in (
            (W.EARLY, early), (W.OTHER_KIND, odd), (NORMAL, normal), (W.WAITING, waiting), (W.FALSE_ALARMS, marked)) if n)
    if state in ("off", "stalled"):
        found = ", ".join(filter(None, (look and W.LOOK.format(n=look), counts())))
        return W.OLD, found if state == "stalled" else f"{found}. " + W.SINCE.format(when=day_when(last_check, now))
    late = [s.word for s in statuses if s.phase in (flow.AGAIN, flow.OVERDUE)]
    if look:
        title = W.LOOK.format(n=look)
    elif early:
        title, early = W.COUNT.format(name=W.EARLY, n=early), 0
    elif late:
        title = W.COUNT.format(name=late[0], n=late.count(late[0]))
        waiting -= late.count(late[0])
    elif odd:
        title, odd = W.COUNT.format(name=W.OTHER_KIND, n=odd), 0
    elif normal == len(statuses):
        return W.ALL_NORMAL, W.ALL_NORMAL_DETAIL
    elif waiting == len(statuses):
        return W.ALL_WAITING, W.ALL_WAITING_DETAIL.format(when=day_when(first_due, now))
    else:
        title = W.NOTHING
    return title, counts()


# --- making a rule -----------------------------------------------------------

def recent_times(rule, matched):
    """When the files of this rule came out, newest first, one for each day. matched is files.snapshot."""
    matched = names.of_one_bot(rule, matched)  # the same files as flow.one_off_reason looks at
    days = {}
    for moment in sorted(datetime.fromtimestamp(mtime / 1e9) for _, mtime in matched.values()):
        days[moment.date()] = moment
    return sorted(days.values(), reverse=True)[:RECENT]


def recent_title(times, one_off):
    if one_off:
        return W.MADE
    return W.MADE_OFTEN if len(times) > 1 else W.MADE_LAST


def usual_time(times):
    """"08:40" if the files come out at about the same time of day, or ""."""
    minutes = [t.hour * 60 + t.minute for t in times]
    if len(minutes) < 2 or max(minutes) - min(minutes) > 60:
        return ""
    middle = int(median(minutes)) // 5 * 5
    return f"{middle // 60:02}:{middle % 60:02}"


def newest(matched, now):
    """The files under a name condition, newest first: a few lines, and how many more there are."""
    lines = [f"{day_when(datetime.fromtimestamp(mtime / 1e9), now)}  {name}"
             for name, (_, mtime) in sorted(matched.items(), key=lambda i: -i[1][1])]
    return lines[:SHOWN], max(len(lines) - SHOWN, 0)


def first_deadline(store, rule, now):
    """(name, deadline, note) for the draft of a rule."""
    due = day_when(flow.next_due(store, rule, now), now)
    return (W.NEXT_DEADLINE, due, "") if rule.id else (W.FIRST_DEADLINE, due, W.FIRST_DEADLINE_NOTE)
