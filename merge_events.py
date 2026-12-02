"""Merge San Jose Nov 17 Ember events into web/data/events.json.

One record per agenda item: the three item 8.1 segments (1907, 3600, 5400
chunks) merge into one record, using only values from those records.
Speaker count 48 is the sum of the two public-hearing segments (25 + 23);
the vote segment had no public comment. Citywide items get the city
center as an approximate location, so they never get distance alerts.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
def load(p):
    return json.loads((ROOT / p).read_text())

ev1907 = load("outputs/one_chunk_events.json")[0]
ev0 = load("outputs/events_chunk_0.json")
ev3600 = load("outputs/events_chunk_3600.json")[0]
ev5400 = load("outputs/events_chunk_5400.json")[0]

merged_81 = dict(ev1907)
merged_81.update({
    "title": "Item 8.1: Pause on Data Center Approvals and Urgency Ordinance",
    "plain_summary": "The Council discussed pausing approvals for new data centers and large energy-use projects until December 8, then voted unanimously to move forward with strong standards for new data centers, with an urgency ordinance so any new standards would take effect immediately.",
    "stage": "approved",
    "vote": {"yes": None, "no": None, "abstain": None, "result": "passed unanimously"},
    "public_comment": {"speakers": 48, "mostly": "support"},
    "next_step": {"what": "Council to take up uniform standards for data centers and large energy-use projects and consider the urgency ordinance", "date": "2026-12-08"},
    "clip_start_sec": 1925,
    "clip_end_sec": 6253,
    "key_quote": "we are calling loudly and clearly for you to put a moratorium on data centers",
})

events = ev0 + [merged_81]
for e in events:
    e["lat"], e["lon"] = 37.3382, -121.8863
    e["approx_location"] = True

out = ROOT / "web" / "data" / "events.json"
out.write_text(json.dumps(events, indent=2))
stats = {
    "meetings": 1,
    "events": len(events),
    "audio_hours_this_run": round(6601 / 3600, 2),
    "ember_calls": 4,
    "input_tokens": 83558,
    "output_tokens": 4012,
    "spent_usd": 0.010362,
    "cost_per_meeting_hour": round(0.010362 / (6601 / 3600), 4),
    "mock": False,
}
(ROOT / "web" / "data" / "stats.json").write_text(json.dumps(stats, indent=2))
print(f"wrote {len(events)} events to {out}")
for e in events:
    print("-", e["title"], "|", e["topic"], "| impact", e["impact"], "|", e["stage"])
print(stats)
