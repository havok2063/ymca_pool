"""Fetch the YMCA lap pool schedule and build a lane-by-lane layout.

Everything that GroupExPro publishes (lap swim, water walking, classes, family swim) is
pulled dynamically. Programs that are *not* published (swim team, lessons, masters) are
inferred: any lanes not claimed by the feed during open hours are treated as reserved,
then labeled using the optional hints in ``pool_programs.json``.
"""

import argparse
import json
import re
from datetime import date, datetime, timedelta
from html import unescape
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

ACCOUNT_ID = 988
LOCATION_ID = 5961
STUDIO_ID = "30110"
URL = "https://www.groupexpro.com/schedule/embed/json_schedule.php"
TIMEZONE = ZoneInfo("America/New_York")

HERE = Path(__file__).parent
DEFAULT_OUTPUT = HERE / "lap_pool_week.json"
DEFAULT_PROGRAMS = HERE / "pool_programs.json"

DAY_ORDER = [
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
]
DEFAULT_LANES = 6

# Left-to-right lane ordering within the pool, mirroring the posted schedule.
KIND_ORDER = [
    "lessons",
    "walking",
    "class",
    "family",
    "other",
    "lap",
    "masters",
    "break",
    "reserved",
    "swim_team",
]
CANCELED_RE = re.compile(r"^\s*cancel+ed\s*[:\-]\s*", re.IGNORECASE)
LANES_RE = re.compile(r"\((\d+)\s+lanes?\)", re.IGNORECASE)


def fetch_payload(params: dict) -> dict:
    """Fetch the schedule feed; accepts plain JSON or a JSONP-wrapped response."""
    request = Request(
        f"{URL}?{urlencode(params)}", headers={"User-Agent": "Mozilla/5.0"}
    )
    with urlopen(request, timeout=30) as response:
        text = response.read().decode("utf-8", errors="replace").strip()
    match = re.fullmatch(r"[A-Za-z0-9_$.]*\s*\(\s*(.*?)\s*\)\s*;?", text, re.DOTALL)
    try:
        return json.loads(match.group(1) if match else text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"Could not parse schedule response: {text[:300]}") from exc


def strip_html(text: str) -> str:
    """Strip HTML tags and entities from a string."""
    return re.sub(r"<[^>]+>", "", unescape(text or "")).replace("\xa0", " ").strip()


def classify(title: str) -> str:
    """Map an event title to a layout kind."""
    t = title.lower()
    if "lap swim" in t:
        return "lap"
    if "water walking" in t:
        return "walking"
    if "lesson" in t:
        return "lessons"
    if "swim team" in t:
        return "swim_team"
    if "masters" in t:
        return "masters"
    if "family swim" in t or "open swim" in t:
        return "family"
    if any(k in t for k in ("zumba", "arthritis", "fitness", "jog", "aqua", "water")):
        return "class"
    return "other"


def hhmm(minutes: int) -> str:
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def time_label(minutes: int) -> str:
    h, m = divmod(minutes, 60)
    return f"{(h + 11) % 12 + 1}:{m:02d}{'am' if h < 12 else 'pm'}"


def parse_clock(value: str) -> int:
    """Parse '5:00am' or '17:30' into minutes since midnight."""
    value = value.strip().lower()
    fmt = "%I:%M%p" if value.endswith(("am", "pm")) else "%H:%M"
    t = datetime.strptime(value, fmt)
    return t.hour * 60 + t.minute


def parse_feed(payload: dict) -> list[dict]:
    """Parse feed rows into event dicts."""
    events = []
    for idx, row in enumerate(payload.get("aaData", [])):
        if len(row) < 6:
            continue
        day_date = datetime.strptime(row[0].strip(), "%A, %B %d, %Y").date()
        start_s, end_s = row[1].split("-", 1)
        raw_title = strip_html(row[2])
        canceled = bool(CANCELED_RE.match(raw_title))
        title = CANCELED_RE.sub("", raw_title)
        lanes_match = LANES_RE.search(title)
        title = LANES_RE.sub("", title).strip()
        events.append(
            {
                "id": idx,
                "date": day_date.isoformat(),
                "day": day_date.strftime("%A"),
                "start_min": parse_clock(start_s),
                "end_min": parse_clock(end_s),
                "title": title,
                "raw_title": raw_title,
                "kind": classify(title),
                "lanes": int(lanes_match.group(1)) if lanes_match else None,
                "category": strip_html(row[5]),
                "instructor": strip_html(row[6]) if len(row) > 6 else "",
                "canceled": canceled,
                "source": "feed",
            }
        )
    return events


def load_programs(path: Path) -> dict:
    """Load the unpublished-program hints; returns an empty config if missing."""
    if not path.exists():
        return {"programs": []}
    return json.loads(path.read_text(encoding="utf-8"))


def programs_for_day(config: dict, day: str) -> list[dict]:
    blocks = []
    for priority, program in enumerate(config.get("programs", [])):
        for block in program.get("schedule", {}).get(day, []):
            blocks.append(
                {
                    "title": program["title"],
                    "kind": program.get("kind") or classify(program["title"]),
                    "start_min": parse_clock(block["start"]),
                    "end_min": parse_clock(block["end"]),
                    "lanes": block.get("lanes"),
                    "priority": priority,
                }
            )
    return blocks


def allocate_slice(
    start: int, end: int, events: list[dict], programs: list[dict], total: int
) -> list[dict]:
    """Decide who occupies how many lanes during [start, end)."""
    active = [e for e in events if e["start_min"] < end and e["end_min"] > start]
    # Programs already under way keep their lanes ahead of ones starting later.
    hinted = sorted(
        (p for p in programs if p["start_min"] < end and p["end_min"] > start),
        key=lambda p: (p["start_min"], p["priority"]),
    )
    counted = [
        e for e in active if e["lanes"] is not None or e["kind"] in ("lap", "walking")
    ]
    uncounted = [e for e in active if e not in counted]

    occupants = []
    used = 0
    for e in counted:
        lanes = min(
            e["lanes"] or (1 if e["kind"] == "walking" else total - used), total - used
        )
        if lanes > 0:
            occupants.append({**e, "lanes": lanes})
            used += lanes

    # Classes don't publish lane counts: give them whatever is left after hinted programs (min 1).
    if uncounted:
        hint_total = sum(p["lanes"] or 0 for p in hinted)
        share_total = max(len(uncounted), total - used - hint_total)
        share_total = min(share_total, total - used)
        for i, e in enumerate(uncounted):
            lanes = share_total // len(uncounted) + (
                1 if i < share_total % len(uncounted) else 0
            )
            if lanes > 0:
                occupants.append({**e, "lanes": lanes})
                used += lanes

    remaining = total - used
    for p in hinted:
        if remaining <= 0:
            break
        lanes = min(p["lanes"] or remaining, remaining)
        occupants.append(
            {
                "title": p["title"],
                "kind": p["kind"],
                "lanes": lanes,
                "source": "posted",
                "canceled": False,
            }
        )
        remaining -= lanes

    if remaining > 0:
        between_classes = any(
            e["kind"] == "class" and e["end_min"] == start for e in events
        ) and any(e["kind"] == "class" and e["start_min"] == end for e in events)
        occupants.append(
            {
                "title": "Break" if between_classes else "Reserved",
                "kind": "break" if between_classes else "reserved",
                "lanes": remaining,
                "source": "inferred",
                "canceled": False,
            }
        )
    return occupants


def kind_rank(kind: str) -> int:
    return KIND_ORDER.index(kind) if kind in KIND_ORDER else len(KIND_ORDER)


def place_lanes(
    occupants: list[dict], previous: dict[tuple, dict], start: int, total: int
) -> list[tuple[dict, int]]:
    """Assign a starting lane to each occupant, keeping continuing blocks where they were."""
    free = [True] * total
    placed: list[tuple[dict, int]] = []
    pending = []
    for occ in occupants:
        lane = next(
            (
                k[3]
                for k, b in previous.items()
                if b["end_min"] == start
                and k[:3] == (occ["title"], occ["kind"], occ["canceled"])
                and k[4] == occ["lanes"]
            ),
            None,
        )
        if lane is not None and all(free[lane : lane + occ["lanes"]]):
            free[lane : lane + occ["lanes"]] = [False] * occ["lanes"]
            placed.append((occ, lane))
        else:
            pending.append(occ)

    for occ in sorted(pending, key=lambda o: (kind_rank(o["kind"]), o["title"])):
        span = occ["lanes"]
        # Prefer keeping the left or right edge of the same program from the previous slice.
        anchors = []
        for k, b in previous.items():
            if b["end_min"] == start and k[:3] == (
                occ["title"],
                occ["kind"],
                occ["canceled"],
            ):
                anchors += [k[3], k[3] + k[4] - span]
        candidates = [a for a in anchors if 0 <= a <= total - span] + list(
            range(total - span + 1)
        )
        lane = next((i for i in candidates if all(free[i : i + span])), None)
        if lane is None:
            # Fragmented: fall back to a clean left-to-right packing for this slice.
            ordered = sorted(
                occupants, key=lambda o: (kind_rank(o["kind"]), o["title"])
            )
            lanes, out = 0, []
            for o in ordered:
                out.append((o, lanes))
                lanes += o["lanes"]
            return out
        free[lane : lane + span] = [False] * span
        placed.append((occ, lane))
    return placed


def build_day_blocks(
    day_date: date, events: list[dict], programs: list[dict], total: int
) -> list[dict]:
    """Slice a day at every boundary, allocate lanes per slice, and merge contiguous blocks."""
    if not events:
        return []
    open_min = min(e["start_min"] for e in events)
    close_min = max(e["end_min"] for e in events)
    points = {open_min, close_min}
    for item in events + programs:
        for m in (item["start_min"], item["end_min"]):
            if open_min < m < close_min:
                points.add(m)
    points = sorted(points)

    blocks: list[dict] = []
    open_blocks: dict[tuple, dict] = {}
    for start, end in zip(points, points[1:]):
        occupants = allocate_slice(start, end, events, programs, total)
        placed = place_lanes(occupants, open_blocks, start, total)
        next_open: dict[tuple, dict] = {}
        for occ, lane in placed:
            key = (occ["title"], occ["kind"], occ["canceled"], lane, occ["lanes"])
            block = open_blocks.get(key)
            if block and block["end_min"] == start:
                block["end_min"] = end
            else:
                block = {
                    "title": occ["title"],
                    "kind": occ["kind"],
                    "source": occ["source"],
                    "canceled": occ["canceled"],
                    "instructor": occ.get("instructor", ""),
                    "lane_start": lane,
                    "lane_span": occ["lanes"],
                    "start_min": start,
                    "end_min": end,
                }
                blocks.append(block)
            next_open[key] = block
        open_blocks = next_open

    for block in blocks:
        start_dt = datetime.combine(
            day_date, datetime.min.time(), TIMEZONE
        ) + timedelta(minutes=block["start_min"])
        end_dt = datetime.combine(day_date, datetime.min.time(), TIMEZONE) + timedelta(
            minutes=block["end_min"]
        )
        block.update(
            {
                "date": day_date.isoformat(),
                "day": day_date.strftime("%A"),
                "start": start_dt.isoformat(timespec="seconds"),
                "end": end_dt.isoformat(timespec="seconds"),
                "start_time": time_label(block["start_min"]),
                "end_time": time_label(block["end_min"]),
                "lanes": block["lane_span"],
            }
        )
    return blocks


def build_schedule(payload: dict, config: dict, week_start: date) -> dict:
    """Build the output document from the feed payload and program hints."""
    total = int(config.get("lanes_total", DEFAULT_LANES))
    week_dates = [week_start + timedelta(days=i) for i in range(7)]
    events = [
        e
        for e in parse_feed(payload)
        if week_start.isoformat() <= e["date"] <= week_dates[-1].isoformat()
    ]

    blocks = []
    for day_date in week_dates:
        day_events = [e for e in events if e["date"] == day_date.isoformat()]
        day_programs = programs_for_day(config, day_date.strftime("%A"))
        blocks.extend(build_day_blocks(day_date, day_events, day_programs, total))

    effective = config.get("effective") or {}
    stale = bool(effective) and not (
        effective.get("start", "0000") <= week_dates[-1].isoformat()
        and week_start.isoformat() <= effective.get("end", "9999")
    )

    return {
        "generated_at": datetime.now(TIMEZONE).isoformat(timespec="seconds"),
        "week_start": week_start.isoformat(),
        "week_end": week_dates[-1].isoformat(),
        "lanes_total": total,
        "programs_source": config.get("source"),
        "programs_effective": effective or None,
        "programs_stale": stale,
        "events": [
            {
                **{k: v for k, v in e.items() if k != "id"},
                "start_time": time_label(e["start_min"]),
                "end_time": time_label(e["end_min"]),
            }
            for e in events
        ],
        "blocks": blocks,
    }


def current_week_start(offset_weeks: int = 0) -> date:
    today = datetime.now(TIMEZONE).date()
    return today - timedelta(days=today.weekday()) + timedelta(weeks=offset_weeks)


def fetch_schedule() -> None:
    """Fetch the schedule and write it to a JSON file."""
    parser = argparse.ArgumentParser(
        description="Fetch the YMCA lap pool schedule and build a lane layout."
    )
    parser.add_argument(
        "--output", default=str(DEFAULT_OUTPUT), help="Output JSON path"
    )
    parser.add_argument(
        "--programs",
        default=str(DEFAULT_PROGRAMS),
        help="Unpublished program hints JSON",
    )
    parser.add_argument(
        "--week-offset",
        type=int,
        default=0,
        help="Weeks from the current week (e.g. 1 = next week)",
    )
    args = parser.parse_args()

    week_start = current_week_start(args.week_offset)
    start_dt = datetime.combine(week_start, datetime.min.time(), TIMEZONE)
    payload = fetch_payload(
        {
            "schedule": "",
            "instructor_id": "true",
            "format": "jsonp",
            "a": ACCOUNT_ID,
            "location": LOCATION_ID,
            "studio": STUDIO_ID,
            "start": int(start_dt.timestamp()),
            "end": int((start_dt + timedelta(days=7)).timestamp()),
        }
    )

    config = load_programs(Path(args.programs))
    schedule = build_schedule(payload, config, week_start)
    Path(args.output).write_text(json.dumps(schedule, indent=2), encoding="utf-8")

    print(
        f"Wrote {len(schedule['events'])} feed events / {len(schedule['blocks'])} lane blocks to {args.output}"
    )
    print(f"Week: {schedule['week_start']} to {schedule['week_end']}")
    if schedule["programs_stale"]:
        eff = schedule["programs_effective"]
        print(
            f"Warning: {args.programs} is for {eff.get('start')}..{eff.get('end')}; labels may be out of date."
        )


if __name__ == "__main__":
    fetch_schedule()
