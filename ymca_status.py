import json
import pathlib
from datetime import datetime

path = pathlib.Path(__file__).parent


def read_json():
    """read the lap pool schedule json file"""
    with open(path / "lap_pool_week.json", encoding="utf-8") as f:
        return json.load(f)


def lane_label(lanes: int) -> str:
    return f"Lap Swim ({lanes} lane{'' if lanes == 1 else 's'})"


def build_status(data, now: datetime | None = None):
    """Create a current status dict from the lane-layout blocks."""
    blocks = data.get("blocks", []) if isinstance(data, dict) else data
    total = data.get("lanes_total", 6) if isinstance(data, dict) else 6
    now = (now or datetime.now()).astimezone()
    local_tz = now.tzinfo

    def parse(value: str) -> datetime:
        parsed = datetime.fromisoformat(value)
        return (
            parsed.replace(tzinfo=local_tz)
            if parsed.tzinfo is None
            else parsed.astimezone(local_tz)
        )

    spans = [(parse(b["start"]), parse(b["end"]), b) for b in blocks]

    def active_at(t: datetime) -> list[dict]:
        return [b for s, e, b in spans if s <= t < e]

    def lap_lanes(active: list[dict]) -> int:
        return min(
            total,
            sum(
                b.get("lanes") or 0
                for b in active
                if b.get("kind") == "lap" and not b.get("canceled")
            ),
        )

    def describe(active: list[dict]) -> str:
        if not active:
            return "Closed"
        lanes = lap_lanes(active)
        return lane_label(lanes) if lanes else "No Lap Swim"

    active = active_at(now)
    lanes_free = lap_lanes(active)
    current = describe(active)

    next_desc, next_time = "None", None
    for t in sorted({s for s, _, _ in spans} | {e for _, e, _ in spans}):
        if t <= now:
            continue
        candidate = describe(active_at(t))
        if candidate != current:
            next_desc, next_time = candidate, t
            break

    return {
        "current_time": now.isoformat(timespec="seconds"),
        "now": current,
        "next": next_desc,
        "next_time": next_time.isoformat(timespec="seconds") if next_time else None,
        "lanes_used": (total - lanes_free) if active else 0,
        "lanes_free": lanes_free,
        "active_events": list(dict.fromkeys(b["title"] for b in active)),
    }


def write_status(status: dict):
    """write the status to a json file"""
    with open(path / "status.json", "w", encoding="utf-8") as f:
        json.dump(status, f, indent=2)


def get_status():
    """Build and write the status json file"""
    status = build_status(read_json())
    write_status(status)
    return status


if __name__ == "__main__":
    print(json.dumps(get_status(), indent=2))
