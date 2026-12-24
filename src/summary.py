"""The one-line answers the window gives on top of flow.py. No window code and no verdicts."""

from datetime import datetime
from statistics import median

import engine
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

def group(status):
    """Where the list puts a rule: look (confirmed), early (not confirmed yet), marked, odd (normal, but perhaps the
    file of another bot), waiting or normal."""
    if status.phase:
        return "early" if status.phase == flow.EARLY else "waiting"
    if status.state in (PROBLEM, UNKNOWN):
        return "marked" if status.false_alarm else "look"
    if status.other_kind:
        return "odd"
    return "normal" if status.state == NORMAL else "waiting"


def headline(statuses, state, last_check, first_due, now):
    """(title, detail) that answer "is everything all right?". first_due is the earliest deadline to come."""
    last = W.LAST.format(when=day_when(last_check, now)) if last_check else W.NEVER
    if not statuses:
        return W.NO_RULES, W.NO_RULES_DETAIL
    if state == "off":
        if not last_check:
            return W.NEVER, W.NEVER_DETAIL
        return W.OLD, W.SINCE.format(when=day_when(last_check, now))
    if state == "stalled":
        return W.OLD, last
    groups = [group(s) for s in statuses]
    look, early, marked, odd, waiting, normal = map(
        groups.count, ("look", "early", "marked", "odd", "waiting", "normal"))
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
        return W.ALL_NORMAL, W.ALL_NORMAL_DETAIL.format(last=last)
    elif waiting == len(statuses):
        return W.ALL_WAITING, W.ALL_WAITING_DETAIL.format(when=day_when(first_due, now))
    else:
        title = W.NOTHING
    counts = ", ".join(W.COUNT.format(name=name, n=n) for name, n in (
        (W.EARLY, early), (W.OTHER_KIND, odd), (NORMAL, normal), (W.WAITING, waiting), (W.FALSE_ALARMS, marked)) if n)
    return title, f"{counts}, {last}" if counts else last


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
