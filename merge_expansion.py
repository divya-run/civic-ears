"""Merge expansion chunk outputs into web/data/events.json and refresh stats.

Reads outputs/events_<meeting>_<start>.json files produced by the expansion
workflow (one Ember call per 30-minute chunk), groups records that describe
the same agenda item within a meeting, appends them to the existing
web/data/events.json, and recomputes web/data/stats.json from
traces/ember_trace.jsonl (the only source of spend truth).

Grouping rule: same meeting_id and same normalized title (lowercased, leading
"Item X:" prefix stripped). Within a group the merged record takes the most
advanced stage, the highest impact, the widest clip range, the vote from any
segment that heard one, speaker counts summed across hearing segments, and
the next step from the most advanced segment. New events get the city center
as an approximate location, exactly like the San Jose citywide items, so they
never get distance-based alerts.

Run with no new chunk files and it just refreshes stats from the trace.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
EVENTS = ROOT / "web" / "data" / "events.json"
STATS = ROOT / "web" / "data" / "stats.json"
TRACE = ROOT / "traces" / "ember_trace.jsonl"

STAGE_ORDER = ["introduced", "discussed", "public_hearing", "recommended",
               "continued", "moratorium", "approved", "denied", "withdrawn"]

CITY_CENTERS = {
    "San Jose": (37.3382, -121.8863),
    "Fairfield": (38.2494, -122.0400),
    "Festus": (38.2206, -90.3960),
}


def norm_title(title: str) -> str:
    t = title.lower().strip()
    t = re.sub(r"^item\s+[a-z0-9.\-]+\s*:?\s*", "", t)
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def stage_rank(stage: str | None) -> int:
    try:
        return STAGE_ORDER.index(stage)
    except ValueError:
        return -1


def merge_group(records: list[dict]) -> dict:
    """Fold same-item segment records into one record."""
    records = sorted(records, key=lambda r: stage_rank(r.get("stage")))
    merged = dict(records[0])
    best = records[-1]  # most advanced stage
    merged["title"] = best.get("title") or merged["title"]
    merged["plain_summary"] = best.get("plain_summary") or merged["plain_summary"]
    merged["location_text"] = best.get("location_text") or merged.get("location_text")
    merged["stage"] = best.get("stage")
    merged["impact"] = max(r.get("impact") or 0 for r in records)
    merged["impact_reason"] = best.get("impact_reason") or merged.get("impact_reason")
    for r in records:
        if r.get("vote"):
            merged["vote"] = r["vote"]
            break
    speakers = sum((r.get("public_comment") or {}).get("speakers") or 0 for r in records)
    loudest = max(records, key=lambda r: (r.get("public_comment") or {}).get("speakers") or 0)
    merged["public_comment"] = {
        "speakers": speakers if speakers else None,
        "mostly": (loudest.get("public_comment") or {}).get("mostly", "none"),
    }
    for r in reversed(records):  # most advanced first
        if r.get("next_step"):
            merged["next_step"] = r["next_step"]
            break
    starts = [r["clip_start_sec"] for r in records if r.get("clip_start_sec") is not None]
    ends = [r["clip_end_sec"] for r in records if r.get("clip_end_sec") is not None]
    merged["clip_start_sec"] = min(starts) if starts else None
    merged["clip_end_sec"] = max(ends) if ends else None
    for r in records:
        if r.get("key_quote"):
            merged["key_quote"] = r["key_quote"]
            merged["speaker"] = r.get("speaker")
            break
    return merged


def main() -> None:
    existing = json.loads(EVENTS.read_text()) if EVENTS.exists() else []
    new_files = sorted((ROOT / "outputs").glob("events_fairfield_*.json")) + \
        sorted((ROOT / "outputs").glob("events_festus_*.json"))
    new_events: list[dict] = []
    for f in new_files:
        new_events += json.loads(f.read_text())
    print(f"new chunk files: {[f.name for f in new_files]} ({len(new_events)} raw events)")

    groups: dict[tuple, list[dict]] = {}
    for e in new_events:
        groups.setdefault((e.get("meeting_id"), norm_title(e.get("title", ""))), []).append(e)
    merged_new = [merge_group(rs) for rs in groups.values()]
    for e in merged_new:
        lat, lon = CITY_CENTERS.get(e.get("city"), (None, None))
        e["lat"], e["lon"] = lat, lon
        e["approx_location"] = True
        print(f"  + {e['city']} {e['date']} | {e['title'][:70]} | impact {e['impact']} | {e['stage']}")

    all_events = existing + merged_new
    EVENTS.write_text(json.dumps(all_events, indent=2))

    recs = [json.loads(l) for l in TRACE.read_text().splitlines()
            if l.strip() and not json.loads(l).get("mock")] if TRACE.exists() else []
    audio_recs = [r for r in recs if r.get("audio_seconds")]
    audio_seconds = sum(r["audio_seconds"] for r in audio_recs)
    audio_in = sum(r["input_tokens"] for r in audio_recs)
    spent = round(sum(r["cost_usd"] for r in recs), 6)
    stats = {
        "meetings": len({e["meeting_id"] for e in all_events}),
        "events": len(all_events),
        "audio_hours_this_run": round(audio_seconds / 3600, 2),
        "audio_seconds": int(audio_seconds),
        "audio_tokens_per_sec": round(audio_in / audio_seconds, 2) if audio_seconds else None,
        "ember_calls": len(recs),
        "input_tokens": sum(r["input_tokens"] for r in recs),
        "output_tokens": sum(r["output_tokens"] for r in recs),
        "spent_usd": spent,
        "cost_per_meeting_hour": round(spent / (audio_seconds / 3600), 4) if audio_seconds else None,
        "mock": False,
    }
    STATS.write_text(json.dumps(stats, indent=2))
    print(f"wrote {len(all_events)} events to {EVENTS}")
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
