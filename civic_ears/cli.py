"""civic-ears command line.

  python -m civic_ears.cli fetch   --manifest manifests/california.yaml
  python -m civic_ears.cli run     --manifest manifests/california.yaml --budget 8
  python -m civic_ears.cli alerts  --address "200 E Santa Clara St, San Jose, CA" --city "San Jose" \
                                   --interests data_center,housing
  python -m civic_ears.cli report
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import yaml

from . import alerts as alerts_mod
from .ember import Budget, BudgetExceeded, Ember
from .extract import audio_duration, dump, extract_meeting
from .geo import geocode, place_events

ROOT = Path(__file__).resolve().parent.parent
TRACE = ROOT / "traces" / "ember_trace.jsonl"
MOCK_TRACE = ROOT / "traces" / "mock_trace.jsonl"
EVENTS = ROOT / "web" / "data" / "events.json"
STATS = ROOT / "web" / "data" / "stats.json"


def load_manifest(path: Path) -> list[dict]:
    return yaml.safe_load(path.read_text())["meetings"]


def cmd_fetch(a):
    """Download meeting audio with yt-dlp (works for YouTube, Granicus and most city video hosts)."""
    base = Path(a.manifest).parent
    for m in load_manifest(Path(a.manifest)):
        url = m.get("video_url")
        if not url or str(url).startswith("TODO") or m.get("audio"):
            continue
        out = base / "media" / f"{m['id']}.%(ext)s"
        print(f"fetching {m['id']} ...")
        subprocess.run(["yt-dlp", "-x", "--audio-format", "mp3", "--audio-quality", "9",
                        "-o", str(out), url], check=False)
        print(f"  -> set `audio: media/{m['id']}.mp3` in the manifest")


def cmd_run(a):
    manifest = Path(a.manifest)
    meetings = load_manifest(manifest)[: a.limit or None]
    budget = Budget.load(a.budget, MOCK_TRACE if a.mock else TRACE)
    ember = Ember(budget, mock=a.mock, effort=a.effort)
    by_id = {m["id"]: m for m in meetings}
    existing = json.loads(EVENTS.read_text()) if EVENTS.exists() and not a.fresh else []
    done = {e["meeting_id"] for e in existing}
    all_events = existing
    hours = 0.0
    for m in meetings:
        if m["id"] in done:
            print(f"skip {m['id']} (already extracted)")
            continue
        media = m.get("audio") or m.get("video")
        if media:
            hours += audio_duration((manifest.parent / media).resolve()) / 3600
        mock_events = None
        if a.mock and m.get("mock_events"):
            mock_events = json.loads((manifest.parent / m["mock_events"]).read_text())
        try:
            evs = extract_meeting(ember, m, manifest.parent, a.chunk, mock_events)
        except BudgetExceeded as e:
            print(f"\n{e}\nSaved what we have so far.")
            break
        print(f"{m['id']}: {len(evs)} events  |  spent ${budget.spent_usd:.4f}")
        all_events += evs
        dump(all_events, EVENTS)
    place_events(all_events, by_id, offline=a.offline)
    dump(all_events, EVENTS)
    stats = {
        "meetings": len({e['meeting_id'] for e in all_events}),
        "events": len(all_events),
        "audio_hours_this_run": round(hours, 2),
        "ember_calls": budget.calls,
        "input_tokens": budget.input_tokens,
        "output_tokens": budget.output_tokens,
        "spent_usd": round(budget.spent_usd, 4),
        "cost_per_meeting_hour": round(budget.spent_usd / hours, 4) if hours else None,
        "mock": a.mock,
    }
    STATS.write_text(json.dumps(stats, indent=2))
    print(json.dumps(stats, indent=2))


def cmd_alerts(a):
    events = json.loads(EVENTS.read_text())
    home = (a.lat, a.lon) if a.lat is not None else geocode(a.address)
    if not home:
        sys.exit("Could not geocode that address; pass --lat/--lon.")
    interests = [i for i in a.interests.split(",") if i]
    ranked = alerts_mod.rank(events, home, a.city, interests, a.radius)
    budget = Budget.load(a.budget, MOCK_TRACE if a.mock else TRACE)
    out = alerts_mod.write_alerts(Ember(budget, mock=a.mock, effort="minimal"),
                                  ranked[: a.top], a.address, interests)
    for e in out:
        al = e.get("alert") or {}
        print(f"\n[{e['score']}] {al.get('headline', e['title'])}")
        print(f"   {e['city']} {e['body']} {e['date']}  |  {e.get('distance_mi')} mi")
        print(f"   {al.get('why_you', '')}")
        print(f"   Next: {al.get('what_you_can_do', '')}")
    Path(a.out).write_text(json.dumps(out, indent=2))
    print(f"\nwrote {a.out}  |  total spent ${budget.spent_usd:.4f}")


def cmd_report(a):
    """Summarise the real (non-mock) trace for the submission."""
    if not TRACE.exists():
        sys.exit("No real Ember calls yet (traces/ember_trace.jsonl missing).")
    recs = [json.loads(l) for l in TRACE.read_text().splitlines() if l.strip()]
    by_task: dict[str, dict] = {}
    for r in recs:
        t = by_task.setdefault(r["task"], {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0})
        t["calls"] += 1
        t["input_tokens"] += r["input_tokens"]
        t["output_tokens"] += r["output_tokens"]
        t["cost_usd"] += r["cost_usd"]
    total = sum(t["cost_usd"] for t in by_task.values())
    lines = ["# Muse Ember usage trace", "", f"Model: muse-ember-1.0  |  calls: {len(recs)}  |  "
             f"total: ${total:.4f}", "", "| task | calls | input tokens | output tokens | cost |",
             "|---|---|---|---|---|"]
    for k, t in by_task.items():
        lines.append(f"| {k} | {t['calls']} | {t['input_tokens']:,} | {t['output_tokens']:,} | ${t['cost_usd']:.4f} |")
    lines += ["", "Every call, with prompt preview and token counts: `traces/ember_trace.jsonl`."]
    (ROOT / "traces" / "USAGE.md").write_text("\n".join(lines))
    print("\n".join(lines))


def main():
    p = argparse.ArgumentParser(prog="civic-ears")
    sub = p.add_subparsers(dest="cmd", required=True)

    f = sub.add_parser("fetch"); f.add_argument("--manifest", required=True); f.set_defaults(fn=cmd_fetch)

    r = sub.add_parser("run")
    r.add_argument("--manifest", required=True)
    r.add_argument("--budget", type=float, default=8.0, help="hard cap in USD (default 8)")
    r.add_argument("--chunk", type=int, default=1800, help="seconds of audio per Ember call")
    r.add_argument("--effort", default="low", choices=["minimal", "low", "medium", "high", "max"])
    r.add_argument("--limit", type=int, default=0)
    r.add_argument("--mock", action="store_true")
    r.add_argument("--offline", action="store_true", help="skip geocoding network calls")
    r.add_argument("--fresh", action="store_true", help="ignore existing events.json")
    r.set_defaults(fn=cmd_run)

    al = sub.add_parser("alerts")
    al.add_argument("--address", required=True)
    al.add_argument("--city")
    al.add_argument("--interests", default="")
    al.add_argument("--radius", type=float, default=1.0)
    al.add_argument("--lat", type=float); al.add_argument("--lon", type=float)
    al.add_argument("--top", type=int, default=5)
    al.add_argument("--budget", type=float, default=8.0)
    al.add_argument("--mock", action="store_true")
    al.add_argument("--out", default="alerts.json")
    al.set_defaults(fn=cmd_alerts)

    rp = sub.add_parser("report"); rp.set_defaults(fn=cmd_report)

    a = p.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
