"""Run the Ember alert-writing pass (effort minimal) for alert-worthy events.

For each city in web/data/events.json, rank the real Ember events
(source "audio", impact >= 3) for a demo resident at the city center with
data_center interests, then have Ember write one neutral alert per ranked
event: headline (<=12 words), why_you, what_you_can_do, and a polite neutral
email (<=120 words) that leaves a bracketed blank for the resident's own
view. Never tells residents what position to take.

Writes outputs/alerts.json and merges each alert back into
web/data/events.json so the demo can show the real alert copy.
Use --mock to test the ranking without spending.
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from civic_ears import alerts as alerts_mod  # noqa: E402
from civic_ears.ember import Budget, Ember  # noqa: E402

EVENTS = ROOT / "web" / "data" / "events.json"
TRACE = ROOT / "traces" / "ember_trace.jsonl"
OUT = ROOT / "outputs" / "alerts.json"

# Demo resident per city: city center, data_center interest, 1-mile radius.
HOMES = {
    "San Jose": ((37.3368, -121.8907), "Downtown San Jose (demo home)"),
    "Fairfield": ((38.2494, -122.0400), "Downtown Fairfield (demo home)"),
    "Festus": ((38.2206, -90.3960), "Downtown Festus (demo home)"),
}


def main() -> None:
    p = argparse.ArgumentParser(description="Write real Ember alerts for ranked events.")
    p.add_argument("--budget", type=float, default=float(os.environ.get("BUDGET_STOP_USD", "8.00")))
    p.add_argument("--mock", action="store_true", help="test ranking only; no Ember call")
    p.add_argument("--interests", default="data_center")
    a = p.parse_args()

    events = json.loads(EVENTS.read_text())
    real = [e for e in events if e.get("source") == "audio" and (e.get("impact") or 0) >= 3]
    budget = Budget.load(a.budget, TRACE)
    ember = Ember(budget, mock=a.mock, effort="minimal")
    interests = [i for i in a.interests.split(",") if i]

    all_alerted: list[dict] = []
    for city in sorted({e["city"] for e in real}):
        home, address = HOMES.get(city, ((None, None), f"{city} (demo home)"))
        if home[0] is None:
            print(f"skip {city}: no demo home")
            continue
        ranked = alerts_mod.rank([copy.deepcopy(e) for e in real if e["city"] == city],
                                 home, city, interests, radius_mi=1.0)
        print(f"{city}: {len(ranked)} alert-worthy event(s) at {address}")
        if not ranked:
            continue
        out = alerts_mod.write_alerts(ember, ranked, address, interests)
        for e in out:
            al = e.get("alert") or {}
            print(f"  [{e['score']}] {al.get('headline', e['title'])}")
        all_alerted += out

    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(all_alerted, indent=2))

    # Merge the alert copy back into events.json, matched by meeting + title.
    by_key = {(e["meeting_id"], e["title"]): e for e in all_alerted}
    for e in events:
        hit = by_key.get((e.get("meeting_id"), e.get("title")))
        if hit:
            e["alert"] = hit.get("alert")
            e["score"] = hit.get("score")
            e["distance_mi"] = hit.get("distance_mi")
    EVENTS.write_text(json.dumps(events, indent=2))
    print(f"wrote {len(all_alerted)} alert(s) to {OUT}  |  total spent ${budget.spent_usd:.4f}")


if __name__ == "__main__":
    main()
