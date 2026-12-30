"""Reads the workouts the iPhone app HealthFit exports to iCloud Drive (FIT files).

HealthFit writes every workout of Apple Health, e.g. from an Apple Watch, as one FIT file named
like 2026-12-24-091500-Running-Apple Watch.fit into its iCloud Drive folder, which macOS keeps in
sync. Any other folder with FIT files works too ("fit_dir" in settings.json). Only the start, the
sport, the duration, the distance and the pulse are used; positions are ignored."""
import glob, os, re, struct
from datetime import datetime, timedelta, timezone

from common import SETTINGS

FOLDER = os.path.expanduser(SETTINGS.get("fit_dir") or
                            "~/Library/Mobile Documents/iCloud~com~altifondo~HealthFit/Documents")
FILE_NAME = re.compile(r"^(\d{4}-\d{2}-\d{2})-\d{6}-(.+)-[^-]+\.fit$", re.I)  # date-time-sport-source
FIT_EPOCH = datetime(1989, 12, 31, tzinfo=timezone.utc)
# FIT base type -> struct format and the value that means "not set"
TYPES = {0x00: ("B", 0xFF), 0x01: ("b", 0x7F), 0x02: ("B", 0xFF), 0x83: ("h", 0x7FFF), 0x84: ("H", 0xFFFF),
         0x85: ("i", 0x7FFFFFFF), 0x86: ("I", 0xFFFFFFFF)}
SESSION, RECORD = 18, 20  # message numbers: summary of the workout, one measurement
SPORTS = {1: "Running", 2: "Cycling", 5: "Swimming", 11: "Walking", 17: "Hiking"}
STRENGTH, INDOOR_RUNS = (10, 20), (1, 45)  # (training, strength) and the sub sports treadmill and indoor
MAX_GAP = 30  # seconds between two pulse readings that still count as one stretch
STRETCH = 10  # seconds; a stretch this long slower than MIN_SPEED (m/s) is a break
MIN_SPEED = 0.5


def read_fit(path):
    """{message number: [{field: value}]} of the session and record messages of a FIT file."""
    with open(path, "rb") as fh:
        b = fh.read()
    if len(b) < 14 or b[8:12] != b".FIT":
        raise ValueError("not a FIT file")
    i, end = b[0], b[0] + struct.unpack("<I", b[4:8])[0]
    kinds, out = {}, {SESSION: [], RECORD: []}
    while i < end:
        head = b[i]
        i += 1
        if head & 0x40 and not head & 0x80:  # describes the messages that follow under this number
            order = ">" if b[i + 1] else "<"
            number, n = struct.unpack(order + "HB", b[i + 2:i + 5])
            i += 5
            fields = [b[i + 3 * k:i + 3 * k + 3] for k in range(n)]
            i += 3 * n
            size = sum(f[1] for f in fields)
            if head & 0x20:  # extra fields of the app, only skipped
                n = b[i]
                size += sum(b[i + 3 * k + 2] for k in range(n))
                i += 1 + 3 * n
            wanted, at = [], 0
            for field, length, kind in fields:
                fmt, unset = TYPES.get(kind, (None, None))
                if fmt and struct.calcsize(fmt) == length:
                    wanted.append((field, at, struct.Struct(order + fmt), unset))
                at += length
            kinds[head & 0x0F] = (number, size, wanted)
            continue
        number, size, wanted = kinds[(head >> 5) & 3 if head & 0x80 else head & 0x0F]
        if number in out:
            values = ((field, s.unpack_from(b, i + at)[0], unset) for field, at, s, unset in wanted)
            out[number].append({field: v for field, v, unset in values if v != unset})
        i += size
    return out


def pulse(records):
    """Average pulse and heartbeats per km of a run over the stretches in motion that have a pulse
    reading; {} without one, or with less than 10 minutes or 1 km of it."""
    points = [(r[253], r[5] / 100, r[3]) for r in records if 253 in r and 5 in r and r.get(3)]
    beats = secs = metres = 0
    part = [0, 0, 0]  # beats, seconds and metres of the current stretch
    for (t0, d0, p0), (t1, d1, p1) in zip(points, points[1:]):
        dt = t1 - t0
        if not 0 < dt <= MAX_GAP:
            continue
        part = [part[0] + (p0 + p1) / 2 * dt / 60, part[1] + dt, part[2] + d1 - d0]
        if part[1] >= STRETCH:
            if part[2] / part[1] >= MIN_SPEED:
                beats, secs, metres = beats + part[0], secs + part[1], metres + part[2]
            part = [0, 0, 0]
    if secs < 600 or metres < 1000:
        return {}
    return {"hr": round(beats / (secs / 60)), "beats_km": round(beats / (metres / 1000)),
            "hr_min": round(secs / 60, 1), "hr_km": round(metres / 1000, 2)}


def workout(path):
    """One workout as an activity for review.py, with "start" and "end"."""
    messages = read_fit(path)
    s = messages[SESSION][0]
    kind = (s.get(5), s.get(6))
    start = FIT_EPOCH + timedelta(seconds=s[2])
    name = FILE_NAME.match(os.path.basename(path))
    sport = "Gym" if kind == STRENGTH else SPORTS.get(kind[0]) or (name[2] if name else "Other")
    a = {"start": start, "end": start + timedelta(milliseconds=s.get(7) or 0), "date": start.astimezone().date().isoformat(),
         "sport": sport, "title": "", "min": round((s.get(7) or 0) / 60000), "km": round((s.get(9) or 0) / 100000, 2),
         "known": kind[0] not in (None, 0)}
    if kind[0] == 1:
        a.update({"treadmill": kind[1] in INDOOR_RUNS}, **pulse(messages[RECORD]))
    return a


def same_time(a, b):
    """True if two activities overlap for more than half of the shorter one: the same workout twice."""
    shared = min(a["end"], b["end"]) - max(a["start"], b["start"])
    return shared > min(a["end"] - a["start"], b["end"] - b["start"]) / 2


def workouts(first_day, others=()):
    """The workouts since first_day, oldest first, without those already in others. Apps like Hevy
    and Strava write the same workout to Apple Health again; of such copies the one with a known
    sport stays. [{"error": ...}] if there is nothing to read."""
    if not os.path.isdir(FOLDER):
        return [{"error": f"no folder with FIT files ({FOLDER})"}]
    found, broken = [], 0
    for f in sorted(glob.glob(os.path.join(glob.escape(FOLDER), "**", "*.fit"), recursive=True)):
        name = FILE_NAME.match(os.path.basename(f))
        if name and name[1] < first_day.isoformat():
            continue
        try:
            found.append(workout(f))
        except (OSError, ValueError, KeyError, IndexError, struct.error):
            broken += 1
    kept = []
    for a in sorted(found, key=lambda a: (not a["known"], a["start"])):
        if a["date"] >= first_day.isoformat() and not any(same_time(a, b) for b in [*others, *kept]):
            kept.append(a)
    result = sorted(kept, key=lambda a: a["start"])
    return result + ([{"error": f"{broken} FIT file(s) could not be read"}] if broken else [])
