#!/usr/bin/env python3
"""Collects the data for the weekly and monthly review and cleans up.

Usage:
  review.py sport-query week|month [..]    tells Claude what to fetch from the sport sources in
                                           settings.json ("sport_sources") before the review
  review.py data week [YYYY-Www] [--sport [-]]   data for one week (default: the last full week);
                                           with --sport also the sport Claude has just fetched:
                                           Hevy is read from the transcript (read_hevy),
                                           HealthFit from its files (healthfit.py), other
                                           sources as a JSON list from stdin (--sport -)
  review.py data month [YYYY-MM] [--sport [-]]   the same for a month (default: previous month)
  review.py save-chats < chats.json        stores the chats read from the list on claude.ai/recents
                                           [{id, title, last}] (chat-activity.csv, chats.csv);
                                           lists chats without area
  review.py chat-query [days]              optional, for exact times: JavaScript for you to run
                                           yourself on claude.ai (Claude may not run scripts
                                           there); save-chats takes its result too
  review.py sort-chats < areas.json        remembers the area and subject of those chats
  review.py projects                       known work projects, subjects and private folders
                                           (helps the chat log task to assign chats)
  review.py titles week|month [..]          window titles of the period that no rule could
                                           assign (e.g. slides, ChatGPT) and Claude sessions
                                           outside your project folders, for Claude to sort
  review.py save-titles < titles.json      remembers those decisions in titles.csv
  review.py cleanup                        deletes what is no longer needed

Sources: claude-activity.csv (from export.py), ActivityWatch (apps on the Mac, see
activitywatch.py), chats.csv and chat-activity.csv (claude.ai), Git and GitHub, changed files in
the study folders, the timetable (iCal link in settings.json) and the sport sources (only
read during the review, never stored). Anything that is not set up is skipped.

The review is saved in weeks/ and months/; a chat task can show it from there.

Cleanup:
- ActivityWatch entries older than the two previous months are deleted (at most 3000 per run).
- weeks/YYYY-Www.md is deleted a week after months/ has the review of its month
  (a week belongs to the month of its Sunday).
- months/YYYY-MM.md is deleted after KEEP_MONTHS months.
- chats.csv and chat-activity.csv keep only the current and the two previous months (enough to
  compare the monthly review with the month before); titles.csv the decisions made in that time.
Only files named exactly like above are deleted.

Claude Code time is only the time in which you were active (export.py explains how it is
calculated), and a claude.ai chat counts as FLAT_MIN per day it was last active on (_store_last),
or the same way as Claude Code if the times of the messages are known (chat_activity). Parallel sessions do not count twice. A Claude Code session outside
your project folders counts as Other until its title has been sorted with titles / save-titles,
and towards that target from then on (session_target)."""
import csv, glob, json, os, re, subprocess, sys, urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

sys.dont_write_bytecode = True  # no __pycache__ folder next to the scripts
from common import (AREAS, BASE, PRIVATE_DIRS, REPO_SUBJECTS, SETTINGS, TERM_FOLDER, UNI_DIRS,
                    WORK_DIR, WORK_PROJECTS, area_order, classify, iso, keep_from, local_date,
                    target)
from export import BREAK_MIN, CSV, FLAT_MIN, SESSIONS, TRANSCRIPTS, plain_text
import activitywatch, healthfit

WEEKS = os.path.join(BASE, "weeks")
MONTHS = os.path.join(BASE, "months")
CHATS = os.path.join(BASE, "chats.csv")  # one row per chat and day
CHAT_TIMES = os.path.join(BASE, "chat-activity.csv")  # the spans in which you were active in a chat
CHATS_PENDING = os.path.join(BASE, "chats-pending.json")  # number -> chat id of the last save-chats list
KEEP_MONTHS = 12
LANGUAGE = SETTINGS.get("review_language") or "English"  # chat_language: only for showing the review in the chat
# Folders searched for Git repos (not Desktop/Documents, macOS asks extra for those)
GIT_FOLDERS = list(dict.fromkeys(d for d in [WORK_DIR, *UNI_DIRS, *PRIVATE_DIRS] if d))
SKIP_DIRS = {"node_modules", "build", "dist", "out", "target", "__pycache__", "venv", "Testing"}

MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July",
               "August", "September", "October", "November", "December"]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
WEEK_FILE = re.compile(r"^(\d{4})-W(\d{2})\.md$")
MONTH_FILE = re.compile(r"^(\d{4})-(\d{2})\.md$")
CHAT_COLUMNS = ["date", "title", "area", "subject", "id"]
CHAT_TIME_COLUMNS = ["start_utc", "end_utc", "chat"]
CHAT_DAYS = 7  # chat-query reads the chats of this many days by default
CHAT_CHECK = 1000003  # checksum of the message times, see CHAT_JS and read_chat
CHAT_ID = re.compile(r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")
LAST_KNOWN_MIN = 10  # a chat logged up to this long before its last activity is complete: that was Claude's reply
UNTITLED = "(untitled)"  # a chat claude.ai has not named yet; sorted once it has a title
# A window title that says nothing by itself (decision "context", e.g. "ChatGPT") takes the
# course running at that moment or the activity at most this far before or after it
CONTEXT_MIN = 20
# Window titles are listed for sorting from this many seconds in the period. In a browser the
# limit is lower: looking something up (a web search and the pages opened from it) rarely keeps
# one page open for a whole minute, and that time would never be counted otherwise
TITLE_MIN = 60
BROWSER_TITLE_MIN = 20


# ---------- Helpers ----------

def local(ts):
    """ISO timestamp -> local time without time zone, or None."""
    try:
        t = datetime.fromisoformat(ts.strip().replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return t.astimezone().replace(tzinfo=None) if t.tzinfo else t


def duration(td):
    m = int(round(td.total_seconds() / 60))
    if m == 0:
        return "–"
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def short_day(d):
    return f"{WEEKDAYS[d.weekday()]} {d.day} {MONTH_NAMES[d.month - 1][:3]}"


def cell(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def days_text(days):
    return ", ".join(short_day(d) for d in sorted(days))


def weeks_in(start, end):
    """(ISO week, first day, last day) for every week touching the period, clipped to it."""
    monday = start - timedelta(days=start.weekday())
    while monday <= end:
        yield monday.isocalendar()[1], max(monday, start), min(monday + timedelta(days=6), end)
        monday += timedelta(days=7)


def write_csv(path, header, rows):
    tmp = path + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
    os.replace(tmp, path)


# ---------- Sources ----------

def distribute(spans):
    """spans: [(start, end, key)] -> (total, {key: time}).
    Parallel sessions only count once: time in which several spans run at once is split evenly
    between the keys active at that moment. So the project times add up to exactly the total."""
    points = []
    for s, e, k in spans:
        if e > s:
            points += [(s, 1, k), (e, -1, k)]
    points.sort(key=lambda p: (p[0], p[1]))
    active, share, total, previous = defaultdict(int), defaultdict(timedelta), timedelta(), None
    for t, d, k in points:
        if previous is not None and t > previous:
            now = [x for x, n in active.items() if n > 0]
            if now:
                piece = t - previous
                total += piece
                for x in now:
                    share[x] += piece / len(now)
        active[k] += d
        previous = t
    return total, share


def claude_rows(start_date, end_date):
    """[(start, end, area, project, session)] of claude-activity.csv in local time, assigned to
    the day of the end. session is the id of a session outside the known folders, else ""."""
    rows = []
    if os.path.exists(CSV):
        with open(CSV, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                end = local(r.get("end_utc"))
                if not end or not start_date <= end.date() <= end_date:
                    continue
                start = local(r.get("start_utc")) if r.get("start_utc") else None
                rows.append((start or end - timedelta(minutes=FLAT_MIN), end, r.get("area") or "Other",
                             r.get("project") or "(unknown)", r.get("session") or ""))
    return rows


def session_titles():
    """{session id: title} of the Claude sessions outside the known folders (sessions.csv, which
    export.py keeps)."""
    try:
        with open(SESSIONS, newline="", encoding="utf-8") as fh:
            return {r["session"]: r.get("title") or "" for r in csv.DictReader(fh) if r.get("session")}
    except (OSError, KeyError):
        return {}


def session_target(title, decisions):
    """Where the time of a Claude session outside the known folders goes: the (area, project) its
    title was sorted to with titles / save-titles, exactly like a window title. None while the
    title is unsorted, and for "none", "context" and "Other": the session then stays where its
    folder put it (Other)."""
    decision = decisions.get(title, ("", ""))[1] if title else ""
    if not decision or decision in ("none", "context"):
        return None
    t = target(decision)
    return t if t[0] in AREAS and t[0] != "Other" else None


def claude_spans(start_date, end_date):
    """[(start, end, (area, project))] in local time, assigned to the day of the end. A session
    outside the known folders counts towards what its title was sorted to (session_target)."""
    titles, decisions = session_titles(), activitywatch.load_decisions()
    rows = []
    for s, e, area, project, session in claude_rows(start_date, end_date):
        t = session_target(titles.get(session), decisions) if session else None
        rows.append((s, e, t or (area, project)))
    return rows


def unsorted_sessions(start_date, end_date):
    """{title: (folder, [(start, end)])} of the Claude sessions outside the known folders that
    were active in the period and whose title has not been sorted yet. Sessions the Claude app
    has not named yet are left out, and so are those in the folder of these scripts."""
    titles, decisions = session_titles(), activitywatch.load_decisions()
    found = {}
    for s, e, area, project, session in claude_rows(start_date, end_date):
        title = titles.get(session) if session else None
        if title and title not in decisions and area == "Other" and project != "Weekly review":
            found.setdefault(title, (project, []))[1].append((s, e))
    return found


def merge(intervals):
    """Overlapping (start, end) intervals merged, sorted."""
    out = []
    for s, e in sorted(intervals):
        if out and s <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


def course_times(start_date, end_date):
    """[(start, end, subject or None)] of the timetable courses in the period ([] without timetable)."""
    problem, _, _ = timetable(start_date, end_date)
    if problem:
        return []
    return [(s, e, course_subject(t)) for s, e, t in _timetable["events"] if start_date <= s.date() <= end_date]


def nearest(s, e, known):
    """Target of the activity in known [(start, end, target)] closest to the span s..e,
    if it is at most CONTEXT_MIN away, else None."""
    best, best_gap = None, timedelta(minutes=CONTEXT_MIN)
    for ks, ke, k in known:
        gap = max(ks - e, s - ke, timedelta())
        if gap <= best_gap:
            best, best_gap = k, gap
    return best


def context_target(s, e, courses, known):
    """Where time with a generic window title goes: the course running at that moment, else the
    nearest activity (see nearest), else settings.json "context_default", else None."""
    for cs, ce, subject in courses:
        if cs < e and s < ce:
            return ("Uni", subject or "(general)")
    t = nearest(s, e, known)
    if t:
        return t
    default = SETTINGS.get("context_default")
    return target(default) if default else None


def working_time(start_date, end_date):
    """Active time in a period as a dict: total, proj {(area, project): time},
    source {(area, project, "claude"|"chats"|"apps"): time}, proj_days, days {date: (total, by_area, from, to)},
    messages, apps {(app, area, project): seconds}, unassigned {app: seconds},
    in_class {subject: Uni time during timetable courses}, chats_uncounted (time in chats that
    do not count as working time, see chat_target), notes."""
    spans = [(s, e, (a, p, "claude")) for s, e, (a, p) in claude_spans(start_date, end_date)]
    messages = len(spans)
    chats, other_chats = chat_spans(start_date, end_date)
    spans += [(s, e, (a, p, "chats")) for s, e, (a, p) in chats]
    notes, unassigned, apps = [], {}, defaultdict(float)
    courses = course_times(start_date, end_date)
    try:
        aw = activitywatch.spans(start_date, end_date)
        for s, e, (a, p), app in aw["assigned"]:
            spans.append((s, e, (a, p, "apps")))
            apps[(app, a, p)] += (e - s).total_seconds()
        unassigned = dict(aw["unassigned"])
        known = [(s, e, (a, p)) for s, e, (a, p, _) in spans]
        for s, e, app, title in aw["context"]:
            t = context_target(s, e, courses, known)
            if t:
                spans.append((s, e, (*t, "apps")))
                apps[(app, *t)] += (e - s).total_seconds()
            else:
                unassigned[app] = unassigned.get(app, 0) + (e - s).total_seconds()
        since = activitywatch.first_entry()
        if since and since > start_date:
            notes.append(f"_Apps on the Mac (ActivityWatch) are only tracked since {short_day(since)}; "
                         "before that only Claude Code counts._")
    except Exception as e:
        notes.append(f"_ActivityWatch not reachable ({type(e).__name__}): Claude Code time only. "
                     "Is ActivityWatch running (icon in the menu bar)?_")
    per_day = defaultdict(list)
    for s, e, k in spans:
        per_day[e.date() if e.time() != datetime.min.time() else (e - timedelta(seconds=1)).date()].append((s, e, k))
    total, proj, source, proj_days, days = timedelta(), defaultdict(timedelta), defaultdict(timedelta), defaultdict(set), {}
    for d, sp in sorted(per_day.items()):
        t, share = distribute(sp)
        total += t
        by_area = defaultdict(timedelta)
        for (a, p, q), time_ in share.items():
            proj[(a, p)] += time_
            source[(a, p, q)] += time_
            proj_days[(a, p)].add(d)
            by_area[a] += time_
        day_start = datetime.combine(d, datetime.min.time())
        days[d] = (t, by_area, max(day_start, min(s for s, _, _ in sp)), max(e for _, e, _ in sp))
    in_class = defaultdict(timedelta)
    lectures = merge((s, e) for s, e, _ in courses)
    for p in {p for _, _, (a, p, _) in spans if a == "Uni"}:
        for s, e in merge((s, e) for s, e, (a, pp, _) in spans if a == "Uni" and pp == p):
            for cs, ce in lectures:
                if cs < e and s < ce:
                    in_class[p] += min(e, ce) - max(s, cs)
    return {"total": total, "proj": proj, "source": source, "proj_days": proj_days, "days": days,
            "messages": messages, "apps": apps, "unassigned": unassigned, "in_class": dict(in_class),
            "chats_uncounted": sum((e - s for s, e in merge(other_chats)), timedelta()), "notes": notes}


def section_working_time(start_date, end_date, is_month):
    z = ["## Working time (active time only: Claude Code + claude.ai chats + apps on the Mac)", ""]
    w = working_time(start_date, end_date)
    total, proj, source, proj_days, days = w["total"], w["proj"], w["source"], w["proj_days"], w["days"]
    messages, apps, unassigned, notes = w["messages"], w["apps"], w["unassigned"], w["notes"]
    if not days:
        return z + notes + ["No tracked working time in this period."]
    areas = sorted({a for a, _ in proj}, key=area_order)

    z += [f"Active time total: **{duration(total)}** on {len(days)} days "
          f"({messages} messages/answers from you in Claude Code)", ""]
    z += ["| Area / project | Active total | of which Claude Code | of which claude.ai chats | of which apps | Days |",
          "|---|---:|---:|---:|---:|---:|"]
    for a in areas:
        ps = sorted(((p, t) for (aa, p), t in proj.items() if aa == a), key=lambda pt: -pt[1])
        subtotal = lambda q: sum((source[(a, p, q)] for p, _ in ps), timedelta())
        a_days = set().union(*(proj_days[(a, p)] for p, _ in ps))
        z.append(f"| **{a}** | **{duration(sum((t for _, t in ps), timedelta()))}** | "
                 f"**{duration(subtotal('claude'))}** | **{duration(subtotal('chats'))}** | "
                 f"**{duration(subtotal('apps'))}** | **{len(a_days)}** |")
        for p, t in ps:
            z.append(f"| – {cell(p)} | {duration(t)} | {duration(source[(a, p, 'claude')])} | "
                     f"{duration(source[(a, p, 'chats')])} | {duration(source[(a, p, 'apps')])} | "
                     f"{len(proj_days[(a, p)])} |")
    z.append(f"| **Total** | **{duration(total)}** | | | | **{len(days)}** |")

    header = " | ".join(areas)
    right = "---:|" * (len(areas) + 1)
    if is_month:
        z += ["", f"| Week | {header} | Total |", f"|---|{right}"]
        for week, a, e in weeks_in(start_date, end_date):
            wd = [v for d, v in days.items() if a <= d <= e]
            z.append(f"| W{week} ({short_day(a)} – {short_day(e)}) | "
                     + " | ".join(duration(sum((v[1][ar] for v in wd), timedelta())) for ar in areas)
                     + f" | {duration(sum((v[0] for v in wd), timedelta()))} |")
    z += ["", f"| Day | {header} | Total | From–To |", f"|---|{right}---|"]
    for d, (t, by_area, a, e) in sorted(days.items()):
        z.append(f"| {short_day(d)} | " + " | ".join(duration(by_area[ar]) for ar in areas)
                 + f" | {duration(t)} | {a:%H:%M}–{e:%H:%M} |")

    if apps:
        z += ["", "| App | Time | Assigned to |", "|---|---:|---|"]
        for (app, a, p), sec in sorted(apps.items(), key=lambda kv: -kv[1])[:15]:
            z.append(f"| {cell(app)} | {duration(timedelta(seconds=sec))} | {a} / {cell(p)} |")
    if any(t >= timedelta(minutes=1) for t in w["in_class"].values()):
        z += ["", "Uni active time during timetable courses (already part of the timetable hours, so count it "
              "only once when adding active time and timetable): "
              + ", ".join(f"{cell(p)} {duration(t)}" for p, t in sorted(w["in_class"].items(), key=lambda pt: -pt[1])
                         if t >= timedelta(minutes=1))]
    if unassigned:
        rest = sorted(unassigned.items(), key=lambda kv: -kv[1])
        subtotal = timedelta(seconds=sum(unassigned.values()))
        z += ["", f"Unassigned (does not count as working time): {duration(subtotal)} – "
              + ", ".join(f"{cell(a)} {duration(timedelta(seconds=s))}" for a, s in rest[:8] if s >= 60)]
    if w["chats_uncounted"] >= timedelta(minutes=1):
        z += ["", "claude.ai chats that do not count as working time (private or unclear, or no area yet): "
              f"{duration(w['chats_uncounted'])}"]
    z += [""] + notes + [
        f"_Active time: Claude Code and claude.ai chats from Claude's reply to your next message (reading, testing, "
        f"writing), gaps over {BREAK_MIN} min count as a flat {FLAT_MIN} min; apps = time in the active window while "
        "you were at the computer, assigned by app, project or file name and by the titles sorted with review.py "
        "titles (generic ones like ChatGPT go to the course or activity around them). Windows of the Claude app only "
        "count via Claude Code and the chats, simultaneous time only counts once. A Claude Code session outside "
        "your project folders counts towards what its title was sorted to, and as Other until then._"]
    return z


def read_chats():
    """Rows of chats.csv as dicts with the CHAT_COLUMNS, or None if there is no log yet.
    A row without an id is a chat that was logged by title only, so its time is not known."""
    if not os.path.exists(CHATS):
        return None
    with open(CHATS, newline="", encoding="utf-8") as fh:
        return [{c: (r.get(c) or "").strip() for c in CHAT_COLUMNS} for r in csv.DictReader(fh)]


def collect_chats(start_date, end_date):
    """{(area, subject, title): days} of the logged claude.ai chats, or None if there is no log yet."""
    rows = read_chats()
    if rows is None:
        return None
    chats = defaultdict(set)
    for r in rows:
        try:
            d = date.fromisoformat(r["date"])
        except ValueError:
            continue
        if start_date <= d <= end_date:
            chats[(r["area"] or "Other", r["subject"], r["title"])].add(d)
    return chats


def chat_target(area, subject):
    """(area, project) that the time in a chat counts for, or None. Like a window title, a chat
    only counts as working time if it is about studying, work or a private project; other
    private chats and unclear ones are listed in the review without adding hours."""
    if area in ("Uni", "Work"):
        return area, subject or "(general)"
    if area == "Private" and subject:
        return area, subject
    return None


def chat_rows(start_date, end_date):
    """[(start, end, chat id)] of your active spans in claude.ai chats (chat-activity.csv, written
    by save-chats), in local time and assigned to the day of the end like claude_spans."""
    rows = []
    if os.path.exists(CHAT_TIMES):
        with open(CHAT_TIMES, newline="", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                end = local(r.get("end_utc"))
                if not end or not start_date <= end.date() <= end_date:
                    continue
                rows.append((local(r.get("start_utc")) or end - timedelta(minutes=FLAT_MIN), end, r.get("chat") or ""))
    return rows


def chat_spans(start_date, end_date):
    """([(start, end, (area, project))] of the chats that count as working time (see chat_target),
    [(start, end)] of the others: private or unclear chats and chats without an area yet)."""
    areas = {r["id"]: (r["area"], r["subject"]) for r in read_chats() or [] if r["id"]}
    counted, rest = [], []
    for s, e, chat in chat_rows(start_date, end_date):
        t = chat_target(*areas.get(chat, ("", "")))
        if t:
            counted.append((s, e, t))
        else:
            rest.append((s, e))
    return counted, rest


def chats_without_times(start_date, end_date):
    """Titles of the chats in the period that were logged by title only (time not known)."""
    rows = read_chats() or []
    timed = {r["title"] for r in rows if r["id"]}
    return {r["title"] for r in rows if not r["id"] and r["title"] not in timed
            and start_date.isoformat() <= r["date"] <= end_date.isoformat()}


def section_chats(start_date, end_date):
    z = ["## claude.ai chats (Chat tab, website and phone)", ""]
    chats = collect_chats(start_date, end_date)
    if chats is None:
        return z + ["No chats logged yet (the daily chat log has not run yet)."]
    if not chats:
        return z + ["No claude.ai chats in this period."]
    info = {r["id"]: (r["area"] or "Other", r["subject"], r["title"]) for r in read_chats() or [] if r["id"]}
    active = defaultdict(timedelta)
    for s, e, chat in chat_rows(start_date, end_date):
        if chat in info:
            active[info[chat]] += e - s
    z += [f"{len(chats)} chats with activity.", "",
          "| Area | Subject / topic | Chat | Days | Active time |", "|---|---|---|---|---:|"]
    for (a, s, t), ds in sorted(chats.items(), key=lambda kv: (area_order(kv[0][0]), kv[0][1], min(kv[1]))):
        time_ = duration(active.get((a, s, t), timedelta()))
        if time_ != "–" and not chat_target(a, s):
            time_ += " (not counted)"
        z.append(f"| {a} | {cell(s)} | {cell(t)} | {days_text(ds)} | {time_} |")
    z += ["", "_Active time in a chat is counted like in Claude Code: from Claude's reply to your next message, gaps "
          f"over {BREAK_MIN} min as a flat {FLAT_MIN} min. For Uni, Work and private projects it is already part of "
          "the working time above (simultaneous time only once); other private chats and unclear ones do not count "
          "as working time. The daily chat log only sees when a chat was last active on a day, so such a day counts "
          f"as a flat {FLAT_MIN} min per chat: the chat times are a minimum._"]
    missing = chats_without_times(start_date, end_date)
    if missing:
        z.append(f"_No time is known for {len(missing)} of these chats: they were logged by title only (before the "
                 "chat log read message times, or they were deleted before it ran)._")
    return z


def git_repos():
    repos = []
    for root in GIT_FOLDERS:
        for folder, dirs, _ in os.walk(root):
            if os.path.isdir(os.path.join(folder, ".git")):
                repos.append(folder)
                dirs[:] = []
                continue
            if folder[len(root):].count(os.sep) >= 3:
                dirs[:] = []
                continue
            dirs[:] = [d for d in dirs if not d.startswith((".", "cmake-build")) and d not in SKIP_DIRS]
    return repos


def gh_json(*args):
    r = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        message = (r.stderr or r.stdout).strip().splitlines()
        raise RuntimeError(f"gh {args[0]} {args[1] if len(args) > 1 else ''}: {message[0] if message else 'error'}")
    return json.loads(r.stdout or "[]")


def collect_git(start_date, end_date):
    """(commits {sha: (area, project, time, subject line)}, prs, issues, note or None)."""
    authors = []
    for key in ("user.email", "user.name"):
        r = subprocess.run(["git", "config", "--global", key], capture_output=True, text=True)
        if r.stdout.strip():
            authors.append(re.escape(r.stdout.strip()))
    commits = {}  # sha -> (area, project, time, subject line)
    since, until = f"{start_date.isoformat()} 00:00:00", f"{end_date.isoformat()} 23:59:59"
    repos = git_repos()
    by_name = {os.path.basename(r): classify(r) for r in repos}
    for repo in repos:
        a, p = classify(repo)
        args = ["git", "-C", repo, "log", "--all", "--no-merges", f"--since={since}", f"--until={until}",
                "--format=%H%x09%aI%x09%s"] + [f"--author={x}" for x in authors]
        r = subprocess.run(args, capture_output=True, text=True, timeout=60)
        for line in r.stdout.splitlines():
            parts = line.split("\t", 2)
            if len(parts) == 3 and parts[0] not in commits:
                commits[parts[0]] = (a, p, local(parts[1]), parts[2])

    # On GitHub: PRs, issues and commits from repos that are not cloned here
    gh_note, prs, issues = None, [], []
    try:
        login = gh_json("api", "user")["login"]
        period = f"{start_date.isoformat()}..{end_date.isoformat()}"
        fields = "repository,title,state,url,createdAt,closedAt"
        seen = set()
        for filt in (f"--created={period}", f"--merged-at={period}"):
            for pr in gh_json("search", "prs", "--author", login, filt, "--json", fields, "--limit", "100"):
                if pr["url"] not in seen:
                    seen.add(pr["url"]); prs.append(pr)
        issues = gh_json("search", "issues", "--author", login, f"--created={period}", "--json", fields, "--limit", "100")
        for c in gh_json("search", "commits", "--author", login, f"--author-date={period}",
                         "--json", "sha,repository,commit", "--limit", "100"):
            info = c.get("commit") or {}
            subject = (info.get("message") or "").splitlines()[0] if info.get("message") else ""
            if c["sha"] not in commits and not subject.startswith("Merge "):
                when = local(((info.get("author") or {}).get("date")) or "")
                repo = (c.get("repository") or {}).get("name") or "?"
                a, p = by_name.get(repo) or next(
                    (("Uni", s) for prefix, s in REPO_SUBJECTS.items() if repo.startswith(prefix)),
                    ("GitHub", repo))
                commits[c["sha"]] = (a, p, when, subject)
    except Exception as e:  # GitHub not reachable: show local commits only
        gh_note = f"_GitHub not queried: {e}_"
    return commits, prs, issues, gh_note


def section_git(start_date, end_date):
    z = ["## Git and GitHub", ""]
    commits, prs, issues, gh_note = collect_git(start_date, end_date)
    if not commits and not prs and not issues:
        z.append("No commits, PRs or issues in this period.")
    if commits:
        groups = defaultdict(list)
        for a, p, t, s in commits.values():
            groups[(a, p)].append((t or datetime.min, s))
        z += [f"{len(commits)} commits.", "", "| Area | Repo | Commits | Days | Examples |", "|---|---|---:|---|---|"]
        for (a, p), cs in sorted(groups.items(), key=lambda kv: (area_order(kv[0][0]), -len(kv[1]))):
            cs.sort(reverse=True)
            ds = {t.date() for t, _ in cs if t != datetime.min}
            examples = "; ".join(cell(s)[:70] for _, s in cs[:8])
            z.append(f"| {a} | {cell(p)} | {len(cs)} | {days_text(ds)} | {examples} |")
    if prs:
        z += ["", "Pull requests:"]
        for pr in prs:
            z.append(f"- {pr['repository'].get('name', '?')}: {pr['title']} ({pr['state']})")
    if issues:
        z += ["", "Issues:"]
        for i in issues:
            z.append(f"- {i['repository'].get('name', '?')}: {i['title']} ({i['state']})")
    if gh_note:
        z += ["", gh_note]
    return z


def section_uni_files(start_date, end_date):
    z = ["## Uni folders: changed files", ""]
    subjects = defaultdict(list)  # subject -> [(time, name)]
    for root in UNI_DIRS:
        for folder, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs if not d.startswith((".", "cmake-build")) and d not in SKIP_DIRS]
            for f in files:
                if f.startswith(".") or f.endswith((".o", ".class", ".pyc")):
                    continue
                try:
                    t = datetime.fromtimestamp(os.path.getmtime(os.path.join(folder, f)))
                except OSError:
                    continue
                if start_date <= t.date() <= end_date:
                    subjects[classify(folder)[1]].append((t, f))
    if not subjects:
        return z + ["No files changed in the study folders." if UNI_DIRS else "No study folders in settings.json."]
    z += ["| Subject | Files | Days | Last changed |", "|---|---:|---|---|"]
    for subject, fs in sorted(subjects.items(), key=lambda kv: -len(kv[1])):
        fs.sort(reverse=True)
        names = ", ".join(cell(n) for n in dict.fromkeys(n for _, n in fs[:6]))
        z.append(f"| {cell(subject)} | {len(fs)} | {days_text({t.date() for t, _ in fs})} | {names} |")
    return z


def ical_events(text):
    """Events (start, end, title) from an iCal file; weekly series are expanded."""
    lines = []
    for line in text.replace("\r\n", "\n").split("\n"):
        if line[:1] in (" ", "\t") and lines:
            lines[-1] += line[1:]
        else:
            lines.append(line)

    def parse(value, param):
        if "VALUE=DATE" in param and "DATE-TIME" not in param:
            return None
        if value.endswith("Z"):
            return datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
        return datetime.strptime(value[:15], "%Y%m%dT%H%M%S")

    events, ev = [], None
    for line in lines:
        if line == "BEGIN:VEVENT":
            ev = {"exdate": set()}
        elif line == "END:VEVENT" and ev is not None:
            s, e = ev.get("start"), ev.get("end")
            if s and e and ev.get("status") != "CANCELLED":
                rule = ev.get("rrule")
                if rule and rule.get("FREQ") == "WEEKLY":
                    step = timedelta(weeks=int(rule.get("INTERVAL", "1")))
                    count = int(rule["COUNT"]) if "COUNT" in rule else 400
                    series_end = parse(rule["UNTIL"], "") if "UNTIL" in rule else s + timedelta(days=400)
                    for i in range(count):
                        a = s + i * step
                        if a > series_end:
                            break
                        if a not in ev["exdate"]:
                            events.append((a, a + (e - s), ev.get("title", "")))
                else:
                    events.append((s, e, ev.get("title", "")))
            ev = None
        elif ev is not None and ":" in line:
            head, value = line.split(":", 1)
            name, _, param = head.partition(";")
            try:
                if name == "DTSTART":
                    ev["start"] = parse(value, param)
                elif name == "DTEND":
                    ev["end"] = parse(value, param)
                elif name == "SUMMARY":
                    ev["title"] = value.replace("\\,", ",").replace("\\;", ";").strip()
                elif name == "STATUS":
                    ev["status"] = value.strip()
                elif name == "RRULE":
                    ev["rrule"] = dict(p.split("=", 1) for p in value.split(";") if "=" in p)
                elif name == "EXDATE":
                    for v in value.split(","):
                        t = parse(v, param)
                        if t:
                            ev["exdate"].add(t)
            except ValueError:
                pass
    return events


_timetable = {}


def timetable(start_date, end_date):
    """(problem or None, {course: [time, days]}, total). The iCal file is fetched once per run."""
    url = SETTINGS.get("timetable_ical")
    if not url:
        return "Not set up yet (no timetable_ical link in settings.json).", {}, timedelta()
    if "events" not in _timetable:
        text, error = None, None
        for attempt in dict.fromkeys([url, url.replace("https://", "http://", 1)]):
            try:
                with urllib.request.urlopen(attempt, timeout=30) as r:
                    text = r.read().decode("utf-8", errors="replace")
                break
            except Exception as e:
                error = e
        _timetable["events"] = ical_events(text) if text is not None else None
        _timetable["error"] = error
    if _timetable["events"] is None:
        return f"_Timetable not available: {_timetable['error']}_", {}, timedelta()
    courses = defaultdict(lambda: [timedelta(), set()])
    total = timedelta()
    for s, e, title in _timetable["events"]:
        if start_date <= s.date() <= end_date:
            courses[title][0] += e - s
            courses[title][1].add(s.date())
            total += e - s
    return None, courses, total


def timetable_by_subject(courses):
    per_subject = defaultdict(timedelta)
    for title, (t, _) in courses.items():
        per_subject[course_subject(title) or "(not mapped)"] += t
    return per_subject


def section_timetable(start_date, end_date):
    z = ["## Uni hours according to the timetable", ""]
    problem, courses, total = timetable(start_date, end_date)
    if problem:
        return z + [problem]
    if not courses:
        return z + ["No courses in this period."]
    per_subject = timetable_by_subject(courses)
    z += [f"Scheduled total: **{duration(total)}**", "", "| Course | Subject | Hours | Days |", "|---|---|---:|---|"]
    for title, (t, ds) in sorted(courses.items(), key=lambda kv: -kv[1][0]):
        subject = course_subject(title)
        z.append(f"| {cell(title)} | {cell(subject or '–')} | {duration(t)} | {days_text(ds)} |")
    z += ["", "Per subject: " + ", ".join(f"{s} {duration(t)}" for s, t in
                                       sorted(per_subject.items(), key=lambda st: -st[1]))]
    return z


def course_subject(title):
    """Subject of a timetable course from settings.json "timetable_subjects" (course code -> subject),
    e.g. {"DB": "Databases"} maps "07_DB2VO" to Databases. None if no code matches."""
    for code, subject in (SETTINGS.get("timetable_subjects") or {}).items():
        if re.search(r"(?<![A-Za-z])" + re.escape(code), title):
            return subject
    return None


SPORT_SOURCES = SETTINGS.get("sport_sources") or []  # "hevy", "healthfit" or the name of another Claude connector
if isinstance(SPORT_SOURCES, str):
    SPORT_SOURCES = [SPORT_SOURCES]
SPORT_NAMES = [{"healthfit": "HealthFit"}.get(s.strip().lower(), s.strip().title()) for s in SPORT_SOURCES]
HAS_HEVY = "Hevy" in SPORT_NAMES
HAS_HEALTHFIT = "HealthFit" in SPORT_NAMES
HEVY_TOOL = "__get_user_workouts"  # the Hevy connector's tool; the id in front of it differs per account
HEVY_HOURS = 3  # only results fetched this recently count, so a review never uses old ones
RUN_TREND_DAYS = 120  # the running trend covers this many days before the end of the period
RUN_TREND = 4  # the running trend compares the median of the last 4 runs with the 4 before
RUN_SAME = 3  # a change of that median under this many percent counts as "about the same"


def number(x):
    """2.5 -> "2.5", 25.0 -> "25" (for kg)."""
    return f"{x:.2f}".rstrip("0").rstrip(".")


def km_text(km):
    return f"{km + 1e-9:.1f} km" if km else "–"


def set_text(kg, reps):
    return f"{number(kg)} kg × {reps}" if kg is not None else "no weight"


def sport_query(kind, value=None):
    """Prints what Claude has to fetch for the review from the sources in "sport_sources"."""
    start_date, end_date, _, _ = period(kind, value, date.today())
    first = previous_period(kind, start_date)[0]  # the previous period too, for the comparison
    others = [n for n in SPORT_NAMES if n not in ("Hevy", "HealthFit")]
    if not SPORT_NAMES:
        print("No sport source is set up. Nothing to fetch; run review.py data without --sport.")
        return
    if HAS_HEVY or others:
        print("Only read from these connectors; never create, change or delete anything there.")
    if HAS_HEALTHFIT:
        print("\nHealthFit: nothing to fetch, review.py reads its files itself.")
    if HAS_HEVY:
        print(f"""
Hevy: call the connector's tool get_user_workouts (full name mcp__<id>{HEVY_TOOL}; if it is not loaded
yet, find it with ToolSearch) with page 1 and pageSize 10. The newest workouts come first. Get page 2, 3
and so on until the last workout on a page is older than {first} or there are no more pages (page_count).
Always use pageSize 10 and skip no page. Do not copy anything from the results: review.py reads them from
the local transcript of this session.""")
    for name in others:
        print(f"""
{name}: with the tools of the {name} connector, get all activities from {first} to {end_date}{
" except weight training, which comes from Hevy" if HAS_HEVY else ""}. If it has the
pulse of runs, also get the runs since {end_date - timedelta(days=RUN_TREND_DAYS)}, for the running trend. Make one JSON list of them,
only with values the connector returned; leave out a key if its value is not known:
[{{"date": "YYYY-MM-DD", "sport": "Cycling", "title": "...", "min": 62, "km": 20.4}},
 {{"date": "YYYY-MM-DD", "sport": "Running", "title": "...", "min": 31, "km": 5.02, "treadmill": false,
  "moving_min": 29.5, "hr": 152}}]
date is the local day, min the duration in minutes, km the distance. Only runs have "treadmill" (true or
false), moving_min (minutes in motion) and hr (average pulse).""")
    print("\nThen run review.py data with " + ("--sport - and pass the JSON list on stdin." if others else "--sport."))


def with_beats(a):
    """A run from the JSON list, with its heartbeats per km worked out from average pulse and pace."""
    try:
        hr, minutes, km = float(a["hr"]), float(a["moving_min"]), float(a["km"])
    except (KeyError, TypeError, ValueError):
        return a
    if "treadmill" not in a or a.get("beats_km") or minutes < 10 or km < 1:
        return a
    return {**a, "hr_min": minutes, "hr_km": km, "beats_km": round(hr * minutes / km)}


def read_list(source):
    """A JSON list, or a JSON list wrapped in a JSON string."""
    data = json.load(source)
    if isinstance(data, str):
        data = json.loads(data)
    return data if isinstance(data, list) else []


def hevy_pages(now):
    """{page: result} of the latest Hevy calls. Claude fetches the workouts with the connector; the
    results are then in the local transcript of its session, and are read from there so that no
    number has to be copied by hand. Only the session with the newest result counts, and in it
    only the page size used last (another size numbers the pages differently)."""
    since, best = now - timedelta(hours=HEVY_HOURS), None
    for f in glob.glob(os.path.join(TRANSCRIPTS, "*", "*.jsonl")):
        calls, results = {}, []
        try:
            if os.path.getmtime(f) < since.timestamp():
                continue
            with open(f, "rb") as fh:
                if not any(HEVY_TOOL.encode() in line for line in fh):
                    continue
            with open(f, encoding="utf-8", errors="ignore") as fh:
                for line in fh:
                    if HEVY_TOOL not in line and not any(c in line for c in calls):
                        continue
                    try:
                        e = json.loads(line)
                        content = e["message"]["content"]
                        time = datetime.fromisoformat(e["timestamp"].replace("Z", "+00:00"))
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue
                    for b in content if isinstance(content, list) else []:
                        if not isinstance(b, dict):
                            continue
                        if b.get("type") == "tool_use" and str(b.get("name")).endswith(HEVY_TOOL):
                            calls[b["id"]] = (b.get("input") or {}).get("pageSize")
                        elif b.get("type") == "tool_result" and b.get("tool_use_id") in calls and time >= since:
                            try:
                                r = json.loads(plain_text(b.get("content")))
                            except ValueError:
                                continue  # an error, or too long for the transcript
                            if isinstance(r, dict) and isinstance(r.get("workouts"), list):
                                results.append((time, calls[b["tool_use_id"]], r))
        except OSError:
            continue
        if results and (best is None or results[-1][0] > best[-1][0]):
            best = results
    return {r.get("page"): r for _, size, r in best or [] if size == best[-1][1]}


def read_hevy(first_day, now=None):
    """The gym workouts Claude has just fetched from Hevy as activities, oldest first, or
    [{"error": ...}] if they do not reach back to first_day."""
    pages = hevy_pages(now or datetime.now(timezone.utc))
    if not pages:
        return [{"error": f"no workouts from Hevy found (fetched in the last {HEVY_HOURS} hours)"}]
    acts, page = {}, 1
    while page in pages:
        for w in pages[page]["workouts"]:
            start, end = local(w.get("start_time") or ""), local(w.get("end_time") or "")
            if start and end:
                acts[w.get("id")] = (start, hevy_activity(w, start, end))
        page += 1
    complete = page > 1 and page > (pages[page - 1].get("page_count") or 0)
    if not complete and not any(start.date() < first_day for start, _ in acts.values()):
        return [{"error": f"the workouts from Hevy do not reach back to {short_day(first_day)}: page {page} is missing"}]
    return [a for _, a in sorted(acts.values(), key=lambda sa: sa[0])]


def hevy_activity(w, start, end):
    exercises, metres = [], 0  # exercise: [name, heaviest kg, reps with it, working sets]
    for x in w.get("exercises") or []:
        name = str(x.get("title") or "?").strip()
        sets = [t for t in x.get("sets") or [] if t.get("type") != "warmup"]
        metres += sum(t.get("distance_meters") or 0 for t in sets)
        if not sets:
            continue
        weighted = [(t["weight_kg"], t.get("reps") or 0) for t in sets if t.get("weight_kg")]
        kg, reps = max(weighted, key=lambda kr: strength(name, *kr)) if weighted else (None, None)
        exercises.append([name, kg, reps, len(sets)])
    return {"date": start.date().isoformat(), "sport": "Gym", "title": str(w.get("title") or "").strip(),
            "min": round((end - start).total_seconds() / 60), "km": round(metres / 1000, 2), "exercises": exercises,
            "start": start.astimezone(), "end": end.astimezone()}


def strength(name, kg, reps):
    """Sort key for sets: more weight is better, then more reps. On assisted exercises the weight
    is the help you get, so there less is better."""
    return (-kg if "assisted" in name.lower() else kg, reps or 0)


def sport_activities(start_date, end_date, sport):
    """([(date, activity)] in the period, sorted, and the errors of the source)."""
    errors = [a["error"] for a in sport if isinstance(a, dict) and a.get("error")]
    acts = []
    for a in sport:
        try:
            d = date.fromisoformat(str(a["date"]))
        except (KeyError, TypeError, ValueError):
            continue
        if start_date <= d <= end_date:
            acts.append((d, a))
    acts.sort(key=lambda da: da[0])
    return acts, errors


def per_sport(acts):
    """{sport: [sessions, minutes, km]}"""
    result = defaultdict(lambda: [0, 0, 0.0])
    for _, a in acts:
        p = result[a.get("sport") or "?"]
        p[0] += 1
        p[1] += int(a.get("min") or 0)
        p[2] += float(a.get("km") or 0)
    return result


def heaviest_sets(acts):
    """{exercise: (kg, reps)} with the heaviest working set in these activities."""
    best = {}
    for _, a in acts:
        for e in a.get("exercises") or []:
            if isinstance(e, list) and len(e) == 4 and e[1] is not None:
                if e[0] not in best or strength(*e[:3]) > strength(e[0], *best[e[0]]):
                    best[e[0]] = (e[1], e[2] or 0)
    return best


def pace_text(minutes, km):
    """27.5 min for 4.32 km -> "6:22 /km"."""
    if not km or not minutes:
        return "–"
    seconds = round(minutes * 60 / km)
    return f"{seconds // 60}:{seconds % 60:02d} /km"


def runs(sport, until):
    """[(date, activity)] of the runs up to a day, oldest first. A run has
    "treadmill"; with a pulse recording also "hr" (average pulse), "beats_km" (heartbeats per km)
    and "hr_min" / "hr_km" (time and distance of the stretches both were taken from)."""
    out = []
    for a in sport or []:
        if not isinstance(a, dict) or "treadmill" not in a:
            continue
        try:
            d = date.fromisoformat(str(a["date"]))
        except (KeyError, TypeError, ValueError):
            continue
        if d <= until:
            out.append((d, a))
    return sorted(out, key=lambda da: da[0])


def beats_km(a):
    """Heartbeats per km of a run, or None without a pulse recording."""
    try:
        value = float(a.get("beats_km"))
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


def median(values):
    v = sorted(values)
    return (v[(len(v) - 1) // 2] + v[len(v) // 2]) / 2


def running_part(start_date, end_date, sport):
    """Lines on the running performance: pace, pulse and heartbeats per km of each run of the
    period, and the trend of the heartbeats per km (the latest runs against the ones before them),
    outdoor and treadmill apart. [] if the period has no run."""
    all_runs = runs(sport, end_date)
    now = [(d, a) for d, a in all_runs if d >= start_date]
    if not now:
        return []
    where = lambda a: "Treadmill" if a.get("treadmill") else "Outdoor"
    number_of = lambda a, key: float(a.get(key) or 0)
    z = ["", "### Running: heartbeats per km", "",
         "Heartbeats per km = average pulse × pace: how many heartbeats one kilometre costs. Lower is better; it "
         "falls when you run the same pace with a lower pulse, or faster with the same pulse.", ""]
    with_pulse = [(d, a) for d, a in now if beats_km(a)]
    if with_pulse:
        z += ["| Day | Where | Distance | Pace | Pulse | Beats per km |", "|---|---|---:|---:|---:|---:|"]
        for d, a in with_pulse:
            z.append(f"| {short_day(d)} | {where(a)} | {km_text(number_of(a, 'km') or number_of(a, 'hr_km'))} | "
                     f"{pace_text(number_of(a, 'hr_min'), number_of(a, 'hr_km'))} | {round(number_of(a, 'hr'))} | "
                     f"{round(beats_km(a))} |")
        z.append("")
    if len(now) > len(with_pulse):
        z += [f"{len(now) - len(with_pulse)} run(s) of this period have no pulse recording and are left out here.", ""]

    def group(part):
        days = (short_day(part[0][0]) if part[0][0] == part[-1][0]
                else f"{short_day(part[0][0])} – {short_day(part[-1][0])}")
        return f"{round(median([v for _, v in part]))} ({len(part)} run{'s' if len(part) != 1 else ''}, {days})"

    lines = []
    for kind in ("Outdoor", "Treadmill"):
        series = [(d, beats_km(a)) for d, a in all_runs if where(a) == kind and beats_km(a)]
        if not series:
            continue
        n = min(RUN_TREND, len(series) // 2)
        if n < 3:
            lines.append(f"| {kind} | {group(series)} | – | too few runs with a pulse for a trend yet |")
            continue
        late, early = series[-n:], series[-2 * n:-n]
        pct = (median([v for _, v in late]) / median([v for _, v in early]) - 1) * 100
        verdict = "about the same" if abs(pct) < RUN_SAME else ("better" if pct < 0 else "worse")
        lines.append(f"| {kind} | {group(late)} | {group(early)} | {'+' if pct >= 0 else '−'}{abs(pct):.1f} %: {verdict} |")
    if lines:
        z += [f"Trend up to {short_day(end_date)} (median heartbeats per km of the latest runs against the runs "
              f"before them, from the last {RUN_TREND_DAYS} days):", "",
              "| Where | Latest runs | Runs before | Change |", "|---|---:|---:|---|"] + lines
        z += ["", "_Outdoor and treadmill are kept apart: on a treadmill the watch only estimates the distance. "
              f"Single runs differ by a few percent (sleep, heat, breaks), so read the trend and not one run; under "
              f"{RUN_SAME} % the change counts as about the same._"]
    return z


def section_sport(start_date, end_date, sport):
    if not SPORT_NAMES and sport is None:
        return ["## Sport", "", "Not set up (sport_sources in settings.json)."]
    z = [f"## Sport ({', '.join(SPORT_NAMES) or 'from the list passed in'})", ""]
    if sport is None:
        return z + ["Not queried."]
    only_gym = " Hevy only records gym workouts, so other sports (e.g. runs) are not known." if SPORT_NAMES == ["Hevy"] else ""
    acts, errors = sport_activities(start_date, end_date, sport)
    if errors:
        z += [f"_Problem: {'; '.join(errors)}. So sport is incomplete here._", ""]
    if not acts and errors:
        return z
    if not acts:
        return z + ["No activities in this period." + only_gym]

    sports = per_sport(acts)
    z += ["| Sport | Sessions | Time | Distance |", "|---|---:|---:|---:|"]
    for name, (n, minutes, km) in sorted(sports.items(), key=lambda kv: -kv[1][1]):
        z.append(f"| {cell(name)} | {n} | {duration(timedelta(minutes=minutes))} | {km_text(km)} |")
    n_total = sum(p[0] for p in sports.values())
    min_total = sum(p[1] for p in sports.values())
    km_total = sum(p[2] for p in sports.values())
    z.append(f"| **Total** | **{n_total}** | **{duration(timedelta(minutes=min_total))}** | "
             f"**{km_text(km_total)}** |")
    z += ["", f"Sport on {len({d for d, _ in acts})} of {(end_date - start_date).days + 1} days."
          + only_gym, ""]

    if (end_date - start_date).days > 7:
        z += ["| Week | Sessions | Time |", "|---|---:|---:|"]
        for week, w_start, w_end in weeks_in(start_date, end_date):
            w = [a for d, a in acts if w_start <= d <= w_end]
            z.append(f"| W{week} ({short_day(w_start)} – {short_day(w_end)}) | {len(w)} | "
                     f"{duration(timedelta(minutes=sum(int(a.get('min') or 0) for a in w)))} |")
        z.append("")

    z += ["| Day | Sport | Title | Duration | Distance | Exercises |", "|---|---|---|---:|---:|---|"]
    exercises = defaultdict(list)  # exercise -> [(date, kg, reps, sets)]
    for d, a in acts:
        ex = [e for e in (a.get("exercises") or []) if isinstance(e, list) and len(e) == 4]
        for name, kg, reps, sets in ex:
            exercises[name].append((d, kg, reps, int(sets or 0)))
        ex_text = f"{len(ex)} exercises, {sum(int(e[3] or 0) for e in ex)} working sets" if ex else ""
        km = float(a.get("km") or 0)
        z.append(f"| {short_day(d)} | {cell(a.get('sport', ''))} | {cell(a.get('title', ''))} | "
                 f"{duration(timedelta(minutes=int(a.get('min') or 0)))} | {km_text(km)} | {ex_text} |")

    if exercises:
        z += ["", "### Gym exercises (without warm-up sets)", "",
              "| Exercise | Sessions | Sets | Best set | First → last session |", "|---|---:|---:|---|---|"]
        for name, entries in sorted(exercises.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            weighted = [e for e in entries if e[1] is not None]
            best = max(weighted, key=lambda e: strength(name, e[1], e[2])) if weighted else None
            progress = (f"{set_text(entries[0][1], entries[0][2])} → {set_text(entries[-1][1], entries[-1][2])}"
                        if len(entries) > 1 else "")
            z.append(f"| {cell(name)} | {len(entries)} | {sum(e[3] for e in entries)} | "
                     f"{set_text(best[1], best[2]) + ' (' + short_day(best[0]) + ')' if best else '–'} | {progress} |")
    return z + running_part(start_date, end_date, sport)


# ---------- Comparison ----------

def previous_period(kind, start_date):
    """(start, end, label) of the week or month before."""
    if kind == "week":
        s = start_date - timedelta(days=7)
        e = s + timedelta(days=6)
        return s, e, f"W{s.isocalendar()[1]}: {short_day(s)} – {short_day(e)}"
    y, m = months_back(start_date.year, start_date.month, 1)
    return date(y, m, 1), start_date - timedelta(days=1), f"{MONTH_NAMES[m - 1]} {y}"


def change(now, before):
    """Difference with an arrow: timedelta -> "+1 h 05 min ▲", numbers -> "−2 ▼", equal -> "±0"."""
    if isinstance(now, timedelta):
        minutes = round((now - before).total_seconds() / 60)
        if minutes == 0:
            return "±0"
        return f"{'+' if minutes > 0 else '−'}{duration(timedelta(minutes=abs(minutes)))} {'▲' if minutes > 0 else '▼'}"
    diff = round(now - before, 1)
    if not diff:
        return "±0"
    text = f"{abs(diff):g}" if isinstance(diff, float) else str(abs(diff))
    return f"{'+' if diff > 0 else '−'}{text} {'▲' if diff > 0 else '▼'}"


def sport_text(n, minutes, km):
    if not n:
        return "–"
    return f"{n} × {duration(timedelta(minutes=minutes))}" + (f", {km_text(km)}" if km else "")


def first_claude_day():
    """Day of the oldest row in claude-activity.csv, or None."""
    try:
        with open(CSV, newline="", encoding="utf-8") as fh:
            days = [local(r.get("end_utc") or "") for r in csv.DictReader(fh)]
    except OSError:
        return None
    days = [d.date() for d in days if d]
    return min(days) if days else None


def section_comparison(kind, start_date, end_date, sport, today):
    p_start, p_end, label = previous_period(kind, start_date)
    word = "week" if kind == "week" else "month"
    z = [f"## Comparison with the previous {word} ({label})", "",
         f"| | This {word} | Previous {word} | Change |", "|---|---:|---:|---:|"]
    row = lambda name, now, before, fmt=str: z.append(
        f"| {name} | {fmt(now)} | {fmt(before)} | {change(now, before)} |")
    now_w, before_w = working_time(start_date, end_date), working_time(p_start, p_end)
    row("**Active time total**", now_w["total"], before_w["total"], lambda t: f"**{duration(t)}**")
    row("Days with active time", len(now_w["days"]), len(before_w["days"]))
    keys = {k for k, t in list(now_w["proj"].items()) + list(before_w["proj"].items()) if t >= timedelta(minutes=1)}
    for a in sorted({a for a, _ in keys}, key=area_order):
        area_time = lambda w: sum((t for (aa, _), t in w["proj"].items() if aa == a), timedelta())
        row(f"**{a}**", area_time(now_w), area_time(before_w), lambda t: f"**{duration(t)}**")
        for _, p in sorted((k for k in keys if k[0] == a),
                           key=lambda k: (-now_w["proj"].get(k, timedelta()), -before_w["proj"].get(k, timedelta()))):
            row(f"– {cell(p)}", now_w["proj"].get((a, p), timedelta()), before_w["proj"].get((a, p), timedelta()), duration)

    problem, now_c, now_total = timetable(start_date, end_date)
    if not problem:
        _, before_c, before_total = timetable(p_start, p_end)
        row("**Uni attendance (timetable)**", now_total, before_total, lambda t: f"**{duration(t)}**")
        now_s, before_s = timetable_by_subject(now_c), timetable_by_subject(before_c)
        for s in sorted(set(now_s) | set(before_s), key=lambda s: -now_s.get(s, timedelta())):
            row(f"– {cell(s)}", now_s.get(s, timedelta()), before_s.get(s, timedelta()), duration)

    now_git, before_git = collect_git(start_date, end_date)[0], collect_git(p_start, p_end)[0]
    row("Commits", len(now_git), len(before_git))
    now_chats, before_chats = collect_chats(start_date, end_date), collect_chats(p_start, p_end)
    if now_chats is not None:
        row("claude.ai chats", len(now_chats), len(before_chats or {}))

    heavier = []
    has_sport = sport is not None and not any(a.get("error") for a in sport)
    if has_sport:
        now_acts, _ = sport_activities(start_date, end_date, sport)
        before_acts, _ = sport_activities(p_start, p_end, sport)
        now_sp, before_sp = per_sport(now_acts), per_sport(before_acts)
        row("**Sport sessions**", len(now_acts), len(before_acts), lambda n: f"**{n}**")
        row("Sport time", timedelta(minutes=sum(v[1] for v in now_sp.values())),
            timedelta(minutes=sum(v[1] for v in before_sp.values())), duration)
        for s in sorted(set(now_sp) | set(before_sp), key=lambda s: -now_sp.get(s, [0, 0, 0])[1]):
            n, b = now_sp.get(s, [0, 0, 0.0]), before_sp.get(s, [0, 0, 0.0])
            z.append(f"| – {cell(s)} | {sport_text(*n)} | {sport_text(*b)} | {change(n[0], b[0])} |")
        now_best, before_best = heaviest_sets(now_acts), heaviest_sets(before_acts)
        heavier = [f"{cell(name)} {set_text(*before_best[name])} → {set_text(*best)}"
                   for name, best in sorted(now_best.items())
                   if name in before_best and strength(name, *best) > strength(name, *before_best[name])]
    if heavier:
        z += ["", f"Gym, best set better than in the previous {word} (more weight, on assisted exercises less help, or more reps): "
              + "; ".join(heavier)]

    notes = []
    first = first_claude_day()
    if p_start < keep_from(today) or (first and first > p_start):
        since = max(keep_from(today), first or keep_from(today))
        notes.append(f"_Claude Code data only goes back to {short_day(since)}, so the previous {word} is "
                     "incomplete; do not read its lower hours as a real change._")
    try:
        since = activitywatch.first_entry()
    except Exception:
        since = None
    if since and since > p_start:
        notes.append(f"_Apps on the Mac are only tracked since {short_day(since)}, so the previous {word} "
                     "has less app time; compare Claude Code time with care._")
    missing = chats_without_times(p_start, p_end)
    if missing:
        notes.append(f"_No time is known for {len(missing)} claude.ai chat(s) of the previous {word} (logged by "
                     "title only), so it has less chat time; do not read that as a real change._")
    if not has_sport and (SPORT_NAMES or sport is not None):
        notes.append("_Sport data is missing or incomplete, so no sport comparison._")
    return z + ([""] + notes if notes else [])


# ---------- Commands ----------

def period(kind, value, today):
    if kind == "week":
        if value:
            m = re.fullmatch(r"(\d{4})-W(\d{1,2})", value)
            if not m:
                sys.exit("Please give the week as YYYY-Www, e.g. 2026-W45")
            monday = date.fromisocalendar(int(m[1]), int(m[2]), 1)
        else:
            monday = today - timedelta(days=today.weekday() + 7)
        sunday = monday + timedelta(days=6)
        year, week, _ = monday.isocalendar()
        title = (f"Week {week}/{year}: {short_day(monday)}{' ' + str(monday.year) if monday.year != sunday.year else ''}"
                 f" – {short_day(sunday)} {sunday.year}")
        return monday, sunday, title, os.path.join(WEEKS, f"{year}-W{week:02d}.md")
    if value:
        m = re.fullmatch(r"(\d{4})-(\d{2})", value)
        if not m:
            sys.exit("Please give the month as YYYY-MM, e.g. 2026-10")
        year, month = int(m[1]), int(m[2])
    else:
        year, month = months_back(today.year, today.month, 1)
    first = date(year, month, 1)
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return first, last, f"Month {MONTH_NAMES[month - 1]} {year}", os.path.join(MONTHS, f"{year}-{month:02d}.md")


def data(kind, value=None, today=None, sport=None):
    today = today or date.today()
    start_date, end_date, title, path = period(kind, value, today)
    if not SPORT_NAMES and not sport:
        sport = None  # no source set up
    if sport is not None:
        sport = [with_beats(a) for a in sport if isinstance(a, dict)]
        if HAS_HEVY:  # the period before too, for the comparison
            sport += read_hevy(previous_period(kind, start_date)[0])
        if HAS_HEALTHFIT:  # older runs too, for the running trend
            sport += healthfit.workouts(min(previous_period(kind, start_date)[0],
                                            end_date - timedelta(days=RUN_TREND_DAYS)),
                                        [a for a in sport if a.get("start") and a.get("end")])
    names = {**{a: a for a in AREAS}, **(SETTINGS.get("area_names") or {})}
    z = [f"# Data for the review · {title}", "",
         f"Review language: {LANGUAGE}. Chat language: {SETTINGS.get('chat_language') or LANGUAGE}. Area names to use: "
         + ", ".join(f"{a} = {names[a]}" for a in AREAS) + ".",
         f"Save the review as: `{os.path.relpath(path, BASE)}`", ""]
    for section in (lambda: section_working_time(start_date, end_date, kind == "month"),
                    lambda: section_chats(start_date, end_date),
                    lambda: section_git(start_date, end_date),
                    lambda: section_uni_files(start_date, end_date),
                    lambda: section_timetable(start_date, end_date),
                    lambda: section_sport(start_date, end_date, sport),
                    lambda: section_comparison(kind, start_date, end_date, sport, today)):
        try:
            z += section()
        except Exception as e:
            z += [f"_Error in this section: {type(e).__name__}: {e}_"]
        z.append("")
    print("\n".join(z))


CHAT_JS = r"""// claude.ai chats since __FROM__ - pass the result to review.py save-chats unchanged
// Only the title and the times of the messages are read, never their content
const from = new Date("__FROM__T00:00:00").getTime(), out = [];
const get = async path => {
  const r = await fetch(path, {headers: {Accept: "application/json"}});
  if (!r.ok || !(r.headers.get("content-type") || "").includes("json")) throw new Error(`HTTP ${r.status}`);
  return r.json();
};
const time = s => Date.parse(String(s).replace(/(\.\d{3})\d+/, "$1"));
try {
  const orgs = (await get("/api/organizations")).filter(o => !o.capabilities || o.capabilities.includes("chat"));
  for (const org of orgs) {
    const base = `/api/organizations/${org.uuid}/chat_conversations`;
    for (let offset = 0; offset < 2000; offset += 50) {
      const list = await get(`${base}?limit=50&offset=${offset}`);
      const recent = list.filter(c => time(c.updated_at) >= from);
      for (const c of recent) {
        const chat = await get(`${base}/${c.uuid}?tree=True&rendering_mode=messages`);
        // All messages in the order they were sent; a reply of Claude carries the time it was done
        const all = (chat.chat_messages || []).filter(m => m.sender === "human" || m.sender === "assistant")
          .map(m => [Math.floor(time(m.created_at) / 1000), m.sender]).filter(m => m[0]).sort((a, b) => a[0] - b[0]);
        // Your messages since the first day: [time, seconds since the message before it (null: none)]
        const mine = all.map((m, i) => [m[0], i ? m[0] - all[i - 1][0] : null, m[1]])
          .filter(m => m[2] === "human" && m[0] * 1000 >= from);
        if (!mine.length) continue;
        const start = mine[0][0];
        out.push({id: c.uuid, title: c.name || "", start, n: mine.length,
                  check: mine.reduce((sum, m) => sum + m[0] + (m[1] === null ? 0 : m[1] + 1), 0) % 1000003,
                  times: mine.map(m => (m[0] - start) + (m[1] === null ? "" : ":" + m[1])).join(" ")});
      }
      if (list.length < 50 || !recent.length) break;
    }
  }
} catch (e) {
  out.push({error: `claude.ai not logged in or not reachable (${e.message})`});
}
out
"""


def chat_query(days=None, today=None):
    """Prints the JavaScript that reads the chats of the last days in the logged-in browser on
    claude.ai (at most back to the first day data is kept for)."""
    today = today or date.today()
    start = max(today - timedelta(days=days or CHAT_DAYS), keep_from(today))
    print(CHAT_JS.replace("__FROM__", start.isoformat()))


def chat_activity(times):
    """{end: start} of your active time in one chat, from [(time of a message of yours, seconds
    since the message before it in that chat, or None for the first one)]. Counted like Claude
    Code in export.py: the span from the message before up to your message, which normally is the
    time since Claude's reply was done (reading, trying, writing). After more than BREAK_MIN, and
    for the first message of a chat, only FLAT_MIN count."""
    flat = timedelta(minutes=FLAT_MIN)
    return {end: end - (timedelta(seconds=gap) if gap is not None and gap <= BREAK_MIN * 60 else flat)
            for end, gap in times}


def read_chat(entry):
    """(id, title, [(time of a message of yours, seconds since the message before it or None)]) of
    one entry of the chat query, or None if it did not arrive unchanged (the number or the
    checksum of the times does not fit). "times" holds one "seconds after start[:seconds since the
    message before]" per message, see CHAT_JS."""
    try:
        start, times = int(entry["start"]), []
        for token in str(entry["times"]).split():
            offset, colon, gap = token.partition(":")
            times.append((start + int(offset), int(gap) if colon else None))
        fits = (len(times) == int(entry["n"]) and all(t >= start and (gap is None or gap >= 0) for t, gap in times)
                and sum(t + (0 if gap is None else gap + 1) for t, gap in times) % CHAT_CHECK == int(entry["check"]))
        chat = str(entry.get("id") or "").strip()
        if not fits or not times or not chat:
            return None
        return (chat, str(entry.get("title") or "").strip(),
                [(datetime.fromtimestamp(t, timezone.utc), gap) for t, gap in times])
    except (KeyError, TypeError, ValueError, OverflowError, OSError):
        return None


def _store_chat(rows, activity, chat, title, times):
    """Adds one chat of the chat query to activity {(chat id, end_utc): start_utc} and to the
    rows of chats.csv (one per day with a message of yours). A chat that was logged by title only
    before keeps the area it got then."""
    spans = chat_activity(times)
    for end, start in spans.items():
        activity[(chat, iso(end))] = iso(start)
    title = title or UNTITLED
    days = {end.astimezone().date().isoformat() for end in spans}
    mine = [r for r in rows if r["id"] == chat]
    same_title = [r for r in rows if not r["id"] and r["title"] == title]
    decided = ([r for r in mine if r["area"]]
               or sorted((r for r in same_title if r["area"]), key=lambda r: (bool(r["subject"]), r["date"])))
    area, subject = (decided[-1]["area"], decided[-1]["subject"]) if decided else ("", "")
    for r in same_title:
        if r["date"] in days:
            r["id"] = chat
            mine.append(r)
    for r in mine:
        r["title"], r["area"], r["subject"] = title, area, subject
    for d in sorted(days - {r["date"] for r in mine}):
        rows.append({"date": d, "title": title, "area": area, "subject": subject, "id": chat})


def _store_title(rows, e):
    """The older form of the chat log: one {date, title, area, subject} without times.
    Returns 1 if the entry is new."""
    try:
        d = date.fromisoformat(str(e["date"])).isoformat()
    except (KeyError, ValueError):
        return 0
    title = str(e.get("title", "")).strip()
    if not title:
        return 0
    known = [r for r in rows if r["date"] == d and r["title"] == title]
    for r in known:
        if not r["id"]:  # a chat with times keeps the area from sort-chats
            r["area"], r["subject"] = str(e.get("area") or "Other"), str(e.get("subject") or "")
    if not known:
        rows.append({"date": d, "title": title, "area": str(e.get("area") or "Other"),
                     "subject": str(e.get("subject") or ""), "id": ""})
    return 0 if known else 1


def _store_last(rows, activity, e, today):
    """Adds one chat of the list on claude.ai/recents: {"id", "title", "last": "YYYY-MM-DD HH:MM"},
    the local time the chat was last active. Only that moment is known, so it counts as a single
    message (FLAT_MIN), and not at all if the log already has the chat up to about then.
    Chats last active today are left for the next run: the list shows a clock time only from the
    next day on. Returns "stored", "known", "today" or None if the entry is not valid."""
    chat = str(e.get("id") or "").strip().lower()
    try:
        last = datetime.strptime(str(e["last"]).strip().replace("T", " "), "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    if not CHAT_ID.match(chat) or last.date() > today:
        return None
    if last.date() == today:
        return "today"
    ends = [local(end) for c, end in activity if c == chat]
    known = any(end and end >= last - timedelta(minutes=LAST_KNOWN_MIN) for end in ends)
    _store_chat(rows, activity, chat, str(e.get("title") or "").strip(), [] if known else [(last.astimezone(), None)])
    return "known" if known else "stored"


def save_chats(entries, today=None):
    """Stores when you were active in each chat (chat-activity.csv) and on which days (chats.csv),
    from the list on claude.ai/recents (see _store_last) or from the result of the chat query
    (chat-query). Then lists the chats that have no area yet, numbered for sort-chats. The older form [{date, title, area, subject}] (chats logged by
    title only, without times) is still accepted."""
    today = today or date.today()
    rows = read_chats() or []
    activity = {}
    if os.path.exists(CHAT_TIMES):
        with open(CHAT_TIMES, newline="", encoding="utf-8") as fh:
            activity = {(r["chat"], r["end_utc"]): r.get("start_utc") or r["end_utc"]
                        for r in csv.DictReader(fh) if r.get("chat") and r.get("end_utc")}
    known, read, by_title, problems = len(activity), 0, None, []
    listed = defaultdict(int)
    for e in entries:
        if not isinstance(e, dict):
            continue
        if e.get("error"):
            problems.append(str(e["error"]))
        elif "last" in e:
            result = _store_last(rows, activity, e, today)
            if result:
                listed[result] += 1
            else:
                problems.append(f"the chat \"{e.get('title') or e.get('id')}\" was skipped: it needs the id from its "
                                "link and \"last\" as YYYY-MM-DD HH:MM, not in the future")
        elif "times" in e:
            chat = read_chat(e)
            if chat:
                read += 1
                _store_chat(rows, activity, *chat)
            else:
                problems.append(f"the chat \"{e.get('title') or e.get('id')}\" did not arrive unchanged and was "
                                "skipped; run the query again and pass its result on exactly as it is")
        else:
            by_title = (by_title or 0) + _store_title(rows, e)
    new = len(activity) - known
    cutoff = keep_from(today)
    keep = sorted((start, end, chat) for (chat, end), start in activity.items()
                  if (local_date(end) or date.min) >= cutoff)
    if keep or os.path.exists(CHAT_TIMES):
        write_csv(CHAT_TIMES, CHAT_TIME_COLUMNS, keep)
    write_csv(CHATS, CHAT_COLUMNS, sorted([r[c] for c in CHAT_COLUMNS] for r in rows))
    if by_title is not None:
        print(f"{by_title} new entries, {len(rows)} in total in chats.csv")
    if listed:
        print(f"{listed['stored']} chats stored, {listed['known']} already known, {listed['today']} last active "
              "today (left for the next run)")
    if read or (by_title is None and not listed):
        print(f"{read} chats read, {new} new messages of yours ({len(keep)} in total in chat-activity.csv)")
    for p in problems:
        print(f"Problem: {p}")

    todo = {}  # chat id -> (first day, title), for the chats without an area
    for r in rows:
        if r["id"] and not r["area"] and r["title"] != UNTITLED:
            todo[r["id"]] = (min(r["date"], todo.get(r["id"], (r["date"],))[0]), r["title"])
    if not todo:
        if os.path.exists(CHATS_PENDING):
            os.remove(CHATS_PENDING)
        print("Nothing to sort.")
        return
    active, pending = defaultdict(timedelta), {}
    for (chat, end), start in activity.items():
        if chat in todo and local(end) and local(start):
            active[chat] += local(end) - local(start)
    print("\n## Chats without an area\n\n| No. | Chat | Days | Active time |\n|---|---|---|---:|")
    for chat, (_, title) in sorted(todo.items(), key=lambda kv: kv[1]):  # the same order on every run
        n = str(len(pending) + 1)
        pending[n] = chat
        days = {date.fromisoformat(r["date"]) for r in rows if r["id"] == chat}
        print(f"| {n} | {cell(title if len(title) <= 160 else title[:157] + '…')} | {days_text(days)} "
              f"| {duration(active[chat])} |")
    print()
    tmp = CHATS_PENDING + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(pending, fh)
    os.replace(tmp, CHATS_PENDING)
    projects(today)


def sort_chats(entries):
    """Remembers the area and subject of chats: [{"no": number from the save-chats list, "area":
    "Uni", "subject": "Java"}] ("id" instead of "no" works too). A chat gets them on all its days."""
    try:
        with open(CHATS_PENDING, encoding="utf-8") as fh:
            pending = json.load(fh)
    except (OSError, ValueError):
        pending = {}
    rows = read_chats() or []
    ids = {r["id"] for r in rows if r["id"]}
    done, counted, skipped = 0, 0, []
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict):
            continue
        chat = pending.get(str(e.get("no", "")).strip()) or str(e.get("id") or "").strip()
        area, subject = str(e.get("area") or "").strip(), str(e.get("subject") or "").strip()
        if chat not in ids or area not in AREAS:
            skipped.append(e.get("no") or e.get("id"))
            continue
        for r in rows:
            if r["id"] == chat:
                r["area"], r["subject"] = area, subject
        done += 1
        counted += chat_target(area, subject) is not None
    write_csv(CHATS, CHAT_COLUMNS, sorted([r[c] for c in CHAT_COLUMNS] for r in rows))
    if os.path.exists(CHATS_PENDING):
        os.remove(CHATS_PENDING)
    print(f"{done} chats sorted; the time of {counted} of them counts as working time (Uni, Work or a private "
          "project)" + (f"; skipped (unknown number, or area not one of {', '.join(AREAS)}): {skipped}"
                        if skipped else ""))


PENDING = os.path.join(BASE, "titles-pending.json")  # number -> title of the last titles list


def titles(kind, value=None, today=None):
    """Prints what Claude should sort for a period: the window titles that no rule could assign,
    or only to an area (at least TITLE_MIN seconds each, browser pages such as web searches from
    BROWSER_TITLE_MIN), and the Claude sessions outside your project folders, by the title the
    Claude app shows for them (also those of the period before, which the comparison shows). Each
    comes with the course running at that time and what you did around it, and gets a number for
    save-titles (titles can be very long)."""
    today = today or date.today()
    start_date, end_date, label, _ = period(kind, value, today)
    first = previous_period(kind, start_date)[0]
    problem = None
    try:
        aw = activitywatch.spans(start_date, end_date)
    except Exception as e:
        aw = {"assigned": [], "titles": {}, "general": {}}
        problem = f"ActivityWatch not reachable ({type(e).__name__}): no window titles to sort."
    courses = course_times(first, end_date)
    known = [(s, e, k) for s, e, k in claude_spans(first, end_date)]
    known += [(s, e, k) for s, e, k, _ in aw["assigned"]]
    known += chat_spans(first, end_date)[0]

    def rows(found, known=known):
        out = []
        for (app, title), sp in found.items():
            seconds = sum((e - s).total_seconds() for s, e in sp)
            if seconds < (BROWSER_TITLE_MIN if activitywatch.is_browser(app) else TITLE_MIN):
                continue
            during, around = defaultdict(float), defaultdict(float)
            for s, e in sp:
                for cs, ce, subject in courses:
                    if cs < e and s < ce:
                        during[subject or "(course without subject)"] += (min(e, ce) - max(s, cs)).total_seconds()
                k = nearest(s, e, [x for x in known if x[0] != s])
                if k and k[1] != "(general)":
                    around["/".join(k)] += (e - s).total_seconds()
            top = lambda d: ", ".join(k for k, _ in sorted(d.items(), key=lambda kv: -kv[1])[:2]) or "–"
            out.append((seconds, title, app, {s.date() for s, _ in sp}, top(during), top(around)))
        return sorted(out, key=lambda r: (-r[0], r[1]))  # the same order on every run

    unassigned, general = rows(aw["titles"]), rows(aw["general"])
    # A session's own time and other unsorted sessions say nothing about where it belongs
    sessions = rows({(folder, title): sp for title, (folder, sp) in unsorted_sessions(first, end_date).items()},
                    [x for x in known if x[2][0] != "Other"])
    print(f"# Titles to sort · {label}\n")
    if problem:
        print(problem + "\n")
    if not unassigned and not general and not sessions:
        print("Nothing to sort.")
        return
    pending = {}
    for heading, column, found in (
            ("Not assigned", "App", unassigned),
            ("Only assigned to an area (give the subject or project if it is clear)", "App", general),
            ("Claude sessions outside your project folders (their time counts as Other until they are sorted)",
             "Folder", sessions)):
        if not found:
            continue
        print(f"## {heading}\n\n| No. | Title | {column} | Time | Days | During a course | Around it |\n|---|---|---|---:|---|---|---|")
        for seconds, title, app, ds, during, around in found:
            n = str(len(pending) + 1)
            pending[n] = title
            short = title if len(title) <= 160 else title[:157] + "…"
            time_ = f"{round(seconds)} s" if seconds < 60 else duration(timedelta(seconds=seconds))
            print(f"| {n} | {cell(short)} | {cell(app)} | {time_} | {days_text(ds)} "
                  f"| {cell(during)} | {cell(around)} |")
        print()
    tmp = PENDING + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(pending, fh, ensure_ascii=False)
    os.replace(tmp, PENDING)
    print("Known projects and subjects:")
    projects(today)


def save_titles(entries, today=None):
    """Remembers decisions [{"no": number from the titles list, "target": ...}] in titles.csv."""
    today = today or date.today()
    try:
        with open(PENDING, encoding="utf-8") as fh:
            pending = json.load(fh)
    except (OSError, ValueError):
        pending = {}
    rows = activitywatch.load_decisions()
    new, skipped = 0, []
    for e in entries:
        title = pending.get(str(e.get("no", "")).strip()) or str(e.get("title", "")).strip()
        decision = str(e.get("target", "")).strip()
        if not title or not activitywatch.valid_decision(decision):
            skipped.append(e.get("no") or e.get("title"))
            continue
        new += title not in rows
        rows[title] = (today.isoformat(), decision)
    write_csv(activitywatch.TITLES, activitywatch.TITLE_COLUMNS,
              sorted((t, d, when) for t, (when, d) in rows.items()))
    if os.path.exists(PENDING):
        os.remove(PENDING)
    print(f"{new} new decisions, {len(rows)} in total in titles.csv"
          + (f"; skipped (unknown number, or target not none, context or an area like Uni/Subject): {skipped}"
             if skipped else ""))


def projects(today=None):
    """Prints the known work projects, subjects and private folders, most recently changed first."""
    today = today or date.today()
    found = {}  # (area, project) -> latest change

    def note(path):
        a, p = classify(path)
        try:
            changed = datetime.fromtimestamp(os.path.getmtime(path)).date()
        except OSError:
            return
        if a != "Other" and not p.startswith("("):
            found[(a, p)] = max(changed, found.get((a, p), date.min))

    def subfolders(folder):
        try:
            return [os.path.join(folder, n) for n in sorted(os.listdir(folder))
                    if not n.startswith(".") and os.path.isdir(os.path.join(folder, n))]
        except OSError:
            return []

    for root in UNI_DIRS:
        for sub in subfolders(root):
            for s in subfolders(sub) if TERM_FOLDER.match(os.path.basename(sub)) else [sub]:
                note(s)
    for sub in subfolders(WORK_PROJECTS) if WORK_PROJECTS else []:
        note(sub)
    for folder in PRIVATE_DIRS:
        note(folder)
    print("Known areas and projects/subjects (folder last changed):")
    for a in AREAS:
        items = sorted(((p, d) for (aa, p), d in found.items() if aa == a), key=lambda pd: (-pd[1].toordinal(), pd[0]))
        if items:
            print(f"- {a}: " + ", ".join(f"{p} ({d.isoformat()})" for p, d in items))
    timetable = list(dict.fromkeys((SETTINGS.get("timetable_subjects") or {}).values()))
    if timetable:
        print("- Uni subjects on the current timetable: " + ", ".join(timetable))
    print("- Other: anything that fits nowhere else")


def months_back(year, month, n):
    i = year * 12 + month - 1 - n
    return i // 12, i % 12 + 1


SHOWN_WEEK = re.compile(r"^\.shown-(\d{4})-W(\d{2})$")
SHOWN_MONTH = re.compile(r"^\.shown-(\d{4})-(\d{2})$")


def remove_old_markers(today):
    """A chat task that shows the reviews may leave markers like .shown-2026-W45 in weeks/ and
    .shown-2026-10 in months/; it only needs the one of the latest period."""
    for folder, pattern in ((WEEKS, SHOWN_WEEK), (MONTHS, SHOWN_MONTH)):
        if not os.path.isdir(folder):
            continue
        for name in os.listdir(folder):
            m = pattern.match(name)
            if not m:
                continue
            try:
                if pattern is SHOWN_WEEK:
                    old = (today - date.fromisocalendar(int(m[1]), int(m[2]), 7)).days > 35
                else:
                    old = (int(m[1]), int(m[2])) < months_back(today.year, today.month, 2)
            except ValueError:
                continue
            if old:
                os.remove(os.path.join(folder, name))


def cleanup(today=None):
    today = today or date.today()
    previous_month = months_back(today.year, today.month, 1)
    cutoff = keep_from(today)
    if os.path.isdir(WEEKS):
        for name in os.listdir(WEEKS):
            m = WEEK_FILE.match(name)
            if not m:
                continue
            try:
                sunday = date.fromisocalendar(int(m[1]), int(m[2]), 7)
            except ValueError:
                continue
            month_done = os.path.exists(os.path.join(MONTHS, f"{sunday.year}-{sunday.month:02d}.md"))
            # Keep a week for at least 7 days, so it can still be shown even if the monthly
            # review of its month runs the same morning
            if (month_done and (today - sunday).days > 7) or (sunday.year, sunday.month) < previous_month:
                os.remove(os.path.join(WEEKS, name))
    remove_old_markers(today)
    if os.path.isdir(MONTHS):
        oldest = months_back(today.year, today.month, KEEP_MONTHS)
        for name in os.listdir(MONTHS):
            m = MONTH_FILE.match(name)
            if m and (int(m[1]), int(m[2])) < oldest:
                os.remove(os.path.join(MONTHS, name))
    decisions = activitywatch.load_decisions()
    keep = {t: v for t, v in decisions.items() if v[0] >= cutoff.isoformat()}
    if len(keep) < len(decisions):
        write_csv(activitywatch.TITLES, activitywatch.TITLE_COLUMNS, sorted((t, d, w) for t, (w, d) in keep.items()))
    if os.path.exists(CHATS):
        with open(CHATS, newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        keep = [r for r in rows if r.get("date", "") >= cutoff.isoformat()]
        if len(keep) < len(rows):
            write_csv(CHATS, CHAT_COLUMNS, [[r.get(c, "") for c in CHAT_COLUMNS] for r in keep])
    if os.path.exists(CHAT_TIMES):
        with open(CHAT_TIMES, newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        keep = [r for r in rows if (local_date(r.get("end_utc") or "") or date.min) >= cutoff]
        if len(keep) < len(rows):
            write_csv(CHAT_TIMES, CHAT_TIME_COLUMNS, [[r.get(c, "") for c in CHAT_TIME_COLUMNS] for r in keep])
    activitywatch.cleanup(cutoff)


if __name__ == "__main__":
    a = sys.argv[1:]
    sport = None  # not queried
    if "--sport" in a:
        i = a.index("--sport")
        listed = a[i + 1:i + 2] == ["-"]
        del a[i:i + 1 + listed]
        sport = read_list(sys.stdin) if listed else []
    if a[:1] == ["data"] and len(a) >= 2 and a[1] in ("week", "month"):
        data(a[1], a[2] if len(a) > 2 else None, sport=sport)
    elif a[:1] == ["sport-query"] and len(a) >= 2 and a[1] in ("week", "month"):
        sport_query(a[1], a[2] if len(a) > 2 else None)
    elif a[:1] == ["titles"] and len(a) >= 2 and a[1] in ("week", "month"):
        titles(a[1], a[2] if len(a) > 2 else None)
    elif a == ["save-titles"]:
        save_titles(json.load(sys.stdin))
    elif a[:1] == ["chat-query"] and (len(a) == 1 or (len(a) == 2 and a[1].isdigit())):
        chat_query(int(a[1]) if len(a) == 2 else None)
    elif a == ["save-chats"]:
        save_chats(read_list(sys.stdin))  # the result may also arrive wrapped in a JSON string
    elif a == ["sort-chats"]:
        sort_chats(json.load(sys.stdin))
    elif a == ["projects"]:
        projects()
    elif a == ["cleanup"]:
        cleanup()
    else:
        sys.exit(__doc__)
