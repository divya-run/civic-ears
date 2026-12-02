"""Decide which events a resident should hear about, then have Ember write
the alert and a ready-to-send comment email.

Relevance = distance x topic interest x impact. Citywide items (no place
named) only alert when impact >= 4 and the resident lives in that city.
"""
from __future__ import annotations

from .ember import Ember
from .geo import miles

STAGE_URGENCY = {"introduced": 1.0, "discussed": 1.0, "public_hearing": 1.3,
                 "recommended": 1.4, "moratorium": 1.2, "continued": 1.1,
                 "approved": 0.9, "denied": 0.6, "withdrawn": 0.3}


def score(event: dict, home: tuple, city: str | None, interests: set[str],
          radius_mi: float) -> float | None:
    if event.get("lat") is not None and not event.get("approx_location"):
        d = miles(home, (event["lat"], event["lon"]))
        event["distance_mi"] = round(d, 2)
        if d > radius_mi * (2 if event["impact"] >= 5 else 1):
            return None
        closeness = max(0.25, 1 - d / (radius_mi * 2))
    else:
        if not city or city.lower() != event["city"].lower() or event["impact"] < 4:
            return None
        event["distance_mi"] = None
        closeness = 0.5
    interest = 1.5 if event["topic"] in interests else (1.0 if not interests else 0.6)
    return round(event["impact"] * closeness * interest * STAGE_URGENCY.get(event["stage"], 1), 3)


def rank(events, home, city, interests, radius_mi=1.0, min_score=1.5):
    out = []
    for e in events:
        s = score(e, home, city, set(interests), radius_mi)
        if s is not None and s >= min_score:
            out.append({**e, "score": s})
    return sorted(out, key=lambda e: -e["score"])


ALERT_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["alerts"],
    "properties": {"alerts": {"type": "array", "items": {
        "type": "object", "additionalProperties": False,
        "required": ["index", "headline", "why_you", "what_you_can_do", "email_subject", "email_body"],
        "properties": {
            "index": {"type": "integer"},
            "headline": {"type": "string", "description": "<= 12 words, concrete"},
            "why_you": {"type": "string", "description": "1 sentence tied to their address/interests"},
            "what_you_can_do": {"type": "string", "description": "the single next action and its deadline"},
            "email_subject": {"type": "string"},
            "email_body": {"type": "string", "description": "<=120 words, polite, neutral; resident fills in their stance"},
        }}}},
}


def write_alerts(ember: Ember, ranked: list[dict], address: str, interests: list[str]) -> list[dict]:
    if not ranked:
        return []
    items = "\n".join(
        f"[{i}] {e['city']} {e['body']} {e['date']} | {e['title']} | stage={e['stage']} | "
        f"impact={e['impact']} | where={e.get('location_text')} | dist_mi={e.get('distance_mi')} | "
        f"next={e.get('next_step')} | {e['plain_summary']}"
        for i, e in enumerate(ranked))
    prompt = (f"Resident address: {address}. Interests: {', '.join(interests) or 'any'}.\n"
              "Write one alert per item below. Stay neutral: never tell them what position to take. "
              "The email should ask for their comment to be entered into the record and leave a "
              "bracketed blank for their own view.\n\n" + items)
    out = ember.call(task="write_alerts", parts=[ember.text_part(prompt)], schema=ALERT_SCHEMA,
                     est_input_tokens=len(prompt) // 3 + 300, max_output_tokens=4000,
                     mock_response={"alerts": [{
                         "index": i, "headline": e["title"],
                         "why_you": f"About {e.get('distance_mi')} mi from you.",
                         "what_you_can_do": (e.get("next_step") or {}).get("what", "Send a comment"),
                         "email_subject": f"Public comment: {e['title']}",
                         "email_body": "Dear Council, please enter my comment into the record: [your view]."}
                         for i, e in enumerate(ranked)]})
    by_i = {a["index"]: a for a in out.get("alerts", [])}
    return [{**e, "alert": by_i.get(i)} for i, e in enumerate(ranked)]
