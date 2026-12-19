"""Write the script with Claude, check it, and assemble the timeline segments.
The Gita verse text ALWAYS comes from data/gita_verses.json - Claude never writes it."""
import json
import os
import random
import re

from .util import ROOT, env, log

MODEL = env("MKA_MODEL", "claude-sonnet-5-5")
DEV = re.compile(r"[\u0900-\u097F]")
LETTER = re.compile(r"[A-Za-z\u0900-\u097F]")
BANNED = ["आत्महत्या", "सुसाइड", "ख़ुदकुशी", "खुदकुशी", "जान दे दूँ", "जान दे दूं",
          "मर जाऊँ", "मर जाऊं", "मर जाना चाहता", "ज़िंदगी ख़त्म कर"]

SYSTEM = """You write short Hindi (Devanagari) video scripts for an Instagram Reels page called "Mann ki Awaaz" (मन की आवाज़).
Voice: intimate and reflective, like a wise friend speaking softly. Never preachy, never shouting.
Audience: Indian, 18-35, watching on a phone.

Hard rules:
1. Write everything in Devanagari Hindi (simple spoken Hindi; a few Urdu words such as दिल, ख़्वाब, सुकून are fine). Hashtags may use Latin letters.
2. The shayari must be ORIGINAL. Never reproduce lines of any existing poet, song or film.
3. Never write, quote or invent any shlok or scripture. Scripture text is supplied by the system, not by you.
4. Never glorify hopelessness, self-harm or suicide. A dark mood is fine, but end with comfort or dignity.
5. Do not blame men or women as a group. No politics, no comparing religions, nothing hateful.
6. The hook is at most 14 words. Each shayari line is at most 9 words. Use loose rhyme (kaafiya) where it feels natural.
7. Output ONLY one JSON object, no markdown fences, no commentary."""

REVIEW_SYSTEM = """You are a strict Hindi editor and safety reviewer for a shayari Reels page.
Check the script for: (a) Hindi spelling or grammar mistakes, (b) lines that sound unnatural or cliched, (c) anything that looks copied from a known song or poet,
(d) any glorification of self-harm or hopelessness, blame of a gender, or hateful content, (e) for Gita scripts: the meaning line must stay faithful to the supplied meaning and must not add any other scripture claim.
Reply ONLY with JSON: {"ok": true|false, "issues": ["short issue", ...]}. Be strict but fair: ok=true only if it is ready to publish."""


def _client():
    import anthropic
    return anthropic.Anthropic()


def _call(system, user, max_tokens=1500):
    msg = _client().messages.create(model=MODEL, max_tokens=max_tokens, system=system,
                                    messages=[{"role": "user", "content": user}])
    return "".join(b.text for b in msg.content if getattr(b, "type", "") == "text")


def _json(text):
    a, b = text.find("{"), text.rfind("}")
    if a < 0 or b < 0:
        raise ValueError("no JSON in model reply")
    return json.loads(text[a:b + 1])


def dev_ratio(s):
    letters = LETTER.findall(s)
    if not letters:
        return 0.0
    return len(DEV.findall(s)) / len(letters)


def validate(d, has_shlok):
    errs = []
    need = ["hook", "shayari", "closer", "caption", "hashtags", "visual_queries"] + (["meaning_line"] if has_shlok else [])
    for k in need:
        if k not in d or not d[k]:
            errs.append(f"missing field {k}")
    if errs:
        return errs
    if not isinstance(d["shayari"], list) or not (4 <= len(d["shayari"]) <= 6):
        errs.append("shayari must be 4-6 lines")
    texts = [d["hook"], d["closer"]] + list(d["shayari"]) + ([d["meaning_line"]] if has_shlok else [])
    for t in texts:
        if not isinstance(t, str) or dev_ratio(t) < 0.85:
            errs.append(f"not Devanagari Hindi: {str(t)[:40]}")
        if len(t.split()) > 24:
            errs.append(f"too long: {t[:40]}")
    if len(d["hook"].split()) > 14:
        errs.append("hook longer than 14 words")
    for ln in d["shayari"]:
        if len(ln.split()) > 10:
            errs.append(f"shayari line too long: {ln[:30]}")
    blob = " ".join(texts + [d["caption"]])
    for w in BANNED:
        if w in blob:
            errs.append(f"banned phrase: {w}")
    if not isinstance(d["hashtags"], list) or not all(h.startswith("#") for h in d["hashtags"]):
        errs.append("hashtags must be a list of #tags")
    if not isinstance(d["visual_queries"], list):
        errs.append("visual_queries must be a list")
    return errs


def pick_verse(cfg, state):
    used = state["used"]["verses"]  # id -> count
    ids = sorted(cfg["verses"], key=lambda i: (used.get(i, 0), random.random()))
    vid = ids[0]
    verse = cfg["verses"][vid]
    n = used.get(vid, 0)
    angle = verse["angles"][n % len(verse["angles"])]
    return verse, angle


def pick_topic(series_id, series, state):
    topics = series.get("topics") or []
    if not topics:
        return None
    used = state["used"]["topics"].setdefault(series_id, {})
    order = sorted(range(len(topics)), key=lambda i: (used.get(str(i), 0), random.random()))
    i = order[0]
    return i, topics[i]


def _user_prompt(series, verse, angle, topic, feedback):
    parts = [f"Series: {series['name']} ({series['name_hi']})", f"Series brief: {series['brief'].strip()}"]
    schema = {"hook": "string", "shayari": ["4 lines"], "closer": "string",
              "caption": "1-2 short lines for the Instagram caption (Devanagari, may include emoji)",
              "hashtags": ["exactly 5 hashtags"], "visual_queries": ["2-3 English stock-video search phrases matching the mood"]}
    if series["has_shlok"]:
        parts.append(f"Gita verse (supplied, do NOT rewrite it): {verse['id']}\nMeaning (Hindi): {verse['meaning_hi']}")
        parts.append(f"Modern problem to connect it to (angle): {angle}")
        schema["meaning_line"] = "string - simple Hindi restatement of the supplied meaning tied to the angle, max 22 words"
    else:
        parts.append(f"Topic for this video: {topic}")
    parts.append("Required JSON shape: " + json.dumps(schema, ensure_ascii=False))
    if feedback:
        parts.append("Fix these problems from the previous attempt / the owner's notes: " + feedback)
    return "\n\n".join(parts)


def assemble(cfg, series_id, series, verse, d):
    segs = [{"kind": "hook", "text": d["hook"].strip(), "voiced": True}]
    if series["has_shlok"]:
        segs.append({"kind": "shlok", "text": verse["sanskrit"], "ref": f"भगवद्गीता {verse['id']}", "voiced": False, "hold": 5.0})
        segs.append({"kind": "meaning", "text": d["meaning_line"].strip(), "voiced": True})
    for ln in d["shayari"]:
        segs.append({"kind": "line", "text": ln.strip(), "voiced": True})
    segs.append({"kind": "closer", "text": d["closer"].strip(), "voiced": True})
    tags = " ".join(d["hashtags"][:5])
    caption = d["caption"].strip()
    if series["has_shlok"]:
        caption += f"\n\n📖 भगवद्गीता {verse['id']}"
    caption += f"\n\n{tags}"
    return {"series": series_id, "series_name": series["name"], "name_hi": series["name_hi"],
            "verse_id": verse["id"] if verse else None, "segments": segs, "caption": caption,
            "visual_queries": d["visual_queries"][:3]}


def _offline(cfg, series_id, series, state):
    samples = json.loads((ROOT / "data/samples.json").read_text(encoding="utf-8")).get(series_id)
    if not samples:
        raise RuntimeError(f"no offline sample for series {series_id}")
    d = random.choice(samples)
    verse = cfg["verses"].get(d.get("verse_id")) if series["has_shlok"] else None
    return d, verse, None


def generate(cfg, state, series_id, feedback=None, offline=False):
    """Return a finished script dict, or raise if no safe script could be produced."""
    series = cfg["series"][series_id]
    if offline:
        d, verse, _ = _offline(cfg, series_id, series, state)
        return assemble(cfg, series_id, series, verse, d), None
    verse = angle = topic = None
    topic_idx = None
    if series["has_shlok"]:
        verse, angle = pick_verse(cfg, state)
    else:
        topic_idx, topic = pick_topic(series_id, series, state)
    fb = feedback
    last_issues = []
    for attempt in range(1, 4):
        try:
            raw = _call(SYSTEM, _user_prompt(series, verse, angle, topic, fb))
            d = _json(raw)
            errs = validate(d, series["has_shlok"])
            if not errs and not env("MKA_SKIP_REVIEW"):
                rv = _json(_call(REVIEW_SYSTEM,
                                 "Script JSON:\n" + json.dumps(d, ensure_ascii=False) +
                                 ("\n\nSupplied Gita meaning: " + verse["meaning_hi"] if verse else ""), 600))
                if not rv.get("ok"):
                    errs = ["reviewer: " + "; ".join(rv.get("issues", [])[:4])]
            if not errs:
                script = assemble(cfg, series_id, series, verse, d)
                _mark_used(state, series, verse, topic_idx, series_id)
                return script, {"verse": verse["id"] if verse else None, "angle": angle, "topic": topic}
            last_issues = errs
            log.warning("attempt %d rejected: %s", attempt, errs)
            fb = ((feedback + " | ") if feedback else "") + "; ".join(errs)
        except Exception as e:  # noqa
            last_issues = [str(e)[:200]]
            log.warning("attempt %d error: %s", attempt, e)
    raise RuntimeError("could not produce an approved script: " + "; ".join(last_issues))


def _mark_used(state, series, verse, topic_idx, series_id):
    if verse:
        state["used"]["verses"][verse["id"]] = state["used"]["verses"].get(verse["id"], 0) + 1
    if topic_idx is not None:
        t = state["used"]["topics"].setdefault(series_id, {})
        t[str(topic_idx)] = t.get(str(topic_idx), 0) + 1
