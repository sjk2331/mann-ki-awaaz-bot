"""One 'tick' of the bot. GitHub Actions runs this every ~15 minutes.
Each tick: read your Telegram replies -> make tomorrow's videos if it's time -> expire/post due items."""
import argparse
import shutil
import sys
import traceback
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import config, instagram, pipeline, scriptgen, storage, tts
from . import state as st
from .telegram import Telegram, buttons_for
from .util import ROOT, dry_run, ensure_system_deps, env, log, now_local

DOW = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
OUT = ROOT / "out"
SLOTS = ("morning", "night")


# ---------- helpers ----------
def slot_dt(cfg, d, slot):
    hh, mm = cfg["slots"][slot].split(":")
    return datetime(d.year, d.month, d.day, int(hh), int(mm), tzinfo=ZoneInfo(cfg["timezone"]))


def sched_of(cfg, item):
    return datetime.fromisoformat(item["scheduled_at"])


def when_str(cfg, item):
    return sched_of(cfg, item).strftime("%a %d %b, %H:%M")


def series_for(cfg, d, slot):
    sid = cfg["week"][DOW[d.weekday()]][slot]
    if sid not in cfg["series"] or not cfg["series"][sid].get("enabled", True):
        raise RuntimeError(f"series '{sid}' for {d} {slot} is missing or disabled in data/series.yaml")
    return sid


# ---------- creating / re-creating a video ----------
def build_and_send(cfg, state, tg, item, feedback=None, offline=False):
    """(Re)generate the script + video for an item, host it, and send the preview to Telegram."""
    ensure_system_deps()
    old_mid, old_r2 = item.get("tg_message_id"), item.get("r2_key")
    script, _meta = scriptgen.generate(cfg, state, item["series"], feedback=feedback, offline=offline)
    ver = item["version"]
    workdir = OUT / f"{item['key']}-v{ver}"
    video, dur, notes = pipeline.make_video(cfg, state, script, workdir)
    r2_key, url = None, None
    if storage.configured():
        r2_key = f"{item['key']}-v{ver}.mp4"
        url = storage.upload(video, r2_key)
    elif not dry_run():
        raise RuntimeError("Cloudflare R2 is not fully set up (needs R2_ACCOUNT_ID, R2_ACCESS_KEY_ID, "
                           "R2_SECRET_ACCESS_KEY, R2_BUCKET, R2_PUBLIC_URL). Needed before real posting.")
    else:
        log.info("R2 not configured - dry run, skipping upload")
    hook = script["segments"][0]["text"]
    cap = (f"🎬 {script['series_name']} • {item['slot']} • posts {when_str(cfg, item)}\n"
           + (f"⚠️ Backup voice was used ({notes.get('voice_engine')}) - listen carefully.\n" if notes.get("fallback_voice") else "")
           + f"\nHook: {hook}\n\n{script['caption'][:420]}\n\n"
           "Tap a button, or reply to this video with notes (e.g. \"make the hook softer\").")
    msg = tg.send_video(video, cap, buttons_for(item["key"], ver), duration=dur)
    if old_mid:
        tg.clear_buttons(old_mid)
    if old_r2 and old_r2 != r2_key:
        storage.delete(old_r2)
    item.update(script=script, r2_key=r2_key, video_url=url, tg_message_id=msg["message_id"],
                status="pending", error=None, duration=dur, notes=notes)
    state["msg_map"][str(msg["message_id"])] = item["key"]
    shutil.rmtree(workdir, ignore_errors=True)
    log.info("sent %s v%s to Telegram", item["key"], ver)


def new_item(cfg, d, slot, series_id):
    return {"key": f"{d.isoformat()}-{slot}", "date": d.isoformat(), "slot": slot, "series": series_id,
            "version": 1, "status": "gen_failed", "scheduled_at": slot_dt(cfg, d, slot).isoformat(),
            "gen_attempts": 0, "post_attempts": 0}


def generate_for(cfg, state, tg, d, slots, offline=False, force=False):
    for slot in slots:
        key = f"{d.isoformat()}-{slot}"
        item = state["items"].get(key)
        if item and not force and (item["status"] != "gen_failed" or item.get("gen_attempts", 0) >= 3):
            continue
        try:
            sid = series_for(cfg, d, slot)
        except Exception as e:  # noqa
            tg.send_text(f"⚠️ Cannot plan {key}: {e}")
            continue
        if item is None:
            item = new_item(cfg, d, slot, sid)
            state["items"][key] = item
        elif force:
            item["version"] += 1
            item["series"] = sid
        item["gen_attempts"] = item.get("gen_attempts", 0) + 1
        try:
            build_and_send(cfg, state, tg, item, offline=offline)
        except Exception as e:  # noqa
            log.error("generation failed for %s: %s\n%s", key, e, traceback.format_exc())
            item["status"] = "gen_failed"
            item["error"] = str(e)[:300]
            tg.send_text(f"⚠️ Could not make {key} ({sid}), try {item['gen_attempts']}/3.\nReason: {str(e)[:300]}")
        st.persist(state, f"generated {key}")


def maybe_generate(cfg, state, tg, now, offline=False):
    hh, mm = cfg["generate_at"].split(":")
    if (now.hour, now.minute) < (int(hh), int(mm)):
        return
    generate_for(cfg, state, tg, (now + timedelta(days=1)).date(), SLOTS, offline=offline)


# ---------- Telegram replies ----------
def _status_text(cfg, state, now):
    lines = []
    for it in sorted(state["items"].values(), key=lambda i: i["scheduled_at"]):
        if datetime.fromisoformat(it["scheduled_at"]) >= now - timedelta(days=1):
            lines.append(f"{when_str(cfg, it)} - {it['series']} - {it['status']}")
    return "📋 Status\n" + ("\n".join(lines) if lines else "Nothing scheduled yet.") + \
           f"\n\nPosting is {'OFF (dry run)' if dry_run() else 'ON'}."


def process_telegram(cfg, state, tg, now, offline=False):
    for u in tg.get_updates(state["telegram_offset"]):
        state["telegram_offset"] = u["update_id"] + 1
        try:
            _handle_update(cfg, state, tg, now, u, offline)
        except Exception as e:  # noqa
            log.error("update failed: %s\n%s", e, traceback.format_exc())
            tg.send_text(f"⚠️ Something went wrong handling that: {str(e)[:250]}")
        st.persist(state, "telegram update")


def _handle_update(cfg, state, tg, now, u, offline):
    cq = u.get("callback_query")
    if cq:
        if str(cq["message"]["chat"]["id"]) != tg.chat_id:
            return
        action, key, ver = cq["data"].split("|")
        item = state["items"].get(key)
        if not item or str(item["version"]) != ver:
            tg.answer_callback(cq["id"], "That is an old version.")
            return
        if action == "a":
            if item["status"] != "pending":
                tg.answer_callback(cq["id"], f"Already {item['status']}.")
                return
            item["status"] = "approved"
            item["approved_at"] = now.isoformat()
            tg.clear_buttons(item["tg_message_id"])
            tg.answer_callback(cq["id"], "Approved ✅")
            late = now >= sched_of(cfg, item)
            tg.send_text(f"✅ Approved: {item['series']} ({item['slot']}). " +
                         ("Posting at the next check (within ~15 min)." if late else f"Will post at {when_str(cfg, item)}.") +
                         ("\n🧪 Dry-run mode: nothing will really be posted yet." if dry_run() else ""))
        elif action == "d":
            if item["status"] in ("pending", "approved"):
                item["status"] = "dropped"
                tg.clear_buttons(item["tg_message_id"])
                tg.answer_callback(cq["id"], "Dropped ❌")
                tg.send_text(f"❌ Dropped: {item['series']} ({item['slot']}). Nothing will be posted for that slot.")
            else:
                tg.answer_callback(cq["id"], f"Already {item['status']}.")
        elif action == "r":
            tg.answer_callback(cq["id"], "Making a new version… (takes a couple of minutes)")
            _redo(cfg, state, tg, item, None, offline)
        return
    m = u.get("message")
    if not m or str(m["chat"]["id"]) != tg.chat_id:
        return
    text = (m.get("text") or "").strip()
    if text.startswith("/status"):
        tg.send_text(_status_text(cfg, state, now))
    elif text.startswith("/start") or text.startswith("/help"):
        tg.send_text("Mann ki Awaaz bot ✅\nI send tomorrow's videos at ~7 PM. Tap Approve/Drop, or REPLY to a video with notes and I will redo it.\n/status shows what is scheduled.")
    elif m.get("reply_to_message") and text:
        key = state["msg_map"].get(str(m["reply_to_message"]["message_id"]))
        item = state["items"].get(key) if key else None
        if item and item["status"] in ("pending", "approved", "gen_failed"):
            tg.send_text("🔁 Got your notes, making a new version…")
            _redo(cfg, state, tg, item, text, offline)
        else:
            tg.send_text("I can only revise a video that is still waiting or approved. Use /status.")
    elif text:
        tg.send_text("To request a change, REPLY directly to the video message with your notes.")


def _redo(cfg, state, tg, item, feedback, offline):
    prev_status, prev_ver = item["status"], item["version"]
    item["version"] += 1
    try:
        build_and_send(cfg, state, tg, item, feedback=feedback, offline=offline)
    except Exception as e:  # noqa
        item["version"] = prev_ver
        item["status"] = prev_status
        tg.send_text(f"⚠️ Could not make a new version: {str(e)[:250]}\nThe previous version is unchanged.")


# ---------- expiry + posting ----------
def expire_and_post(cfg, state, tg, now):
    grace = timedelta(hours=cfg.get("late_grace_hours", 3))
    for item in list(state["items"].values()):
        s = item["status"]
        sched = sched_of(cfg, item)
        if s == "pending" and now >= sched:
            item["status"] = "expired"
            if item.get("tg_message_id"):
                tg.clear_buttons(item["tg_message_id"])
            tg.send_text(f"⏭️ Not approved in time, skipped: {item['series']} ({item['slot']}, {when_str(cfg, item)}).")
        elif s == "approved" and now > sched + grace:
            item["status"] = "missed"
            tg.send_text(f"⏭️ Approved too late, skipped: {item['series']} ({item['slot']}).")
        elif s == "posting" and now - datetime.fromisoformat(item["posting_started"]) > timedelta(minutes=30):
            item["status"] = "needs_check"
            tg.send_text(f"❓ A post for {item['series']} ({item['slot']}) may or may not have gone out. Please check Instagram. I will NOT retry it.")
        elif s == "approved" and sched <= now <= sched + grace:
            _post(cfg, state, tg, item, now)
    st.persist(state, "tick")


def _post(cfg, state, tg, item, now):
    if not item.get("video_url") and not dry_run():
        item["status"] = "failed_post"
        tg.send_text("⚠️ No public video URL for this item (R2 not configured?). Not posted.")
        return
    item["status"] = "posting"
    item["posting_started"] = now.isoformat()
    item["post_attempts"] = item.get("post_attempts", 0) + 1
    st.persist(state, f"posting {item['key']}")
    label = f"{item['series']} ({item['slot']})"
    if dry_run():
        item["status"] = "posted_dry"
        item["posted_at"] = now.isoformat()
        tg.send_text(f"🧪 DRY RUN: this is the moment {label} would have been posted. Nothing was published.")
        return
    try:
        media_id, link = instagram.publish_reel(item["video_url"], item["script"]["caption"])
        item.update(status="posted", posted_at=now.isoformat(), ig_media_id=media_id, permalink=link)
        st.persist(state, f"posted {item['key']}")
        tg.send_text(f"🚀 Posted: {label}\n{link or media_id}")
    except instagram.IGError as e:
        item["error"] = str(e)[:300]
        if item["post_attempts"] >= 3:
            item["status"] = "failed_post"
            tg.send_text(f"⚠️ Instagram refused {label} 3 times. Last error: {item['error']}")
        else:
            item["status"] = "approved"
            if item["post_attempts"] == 1:
                tg.send_text(f"⚠️ Instagram error for {label} (will retry): {item['error']}")
    except Exception as e:  # noqa
        item["status"] = "needs_check"
        item["error"] = str(e)[:300]
        tg.send_text(f"❓ Unclear result posting {label}: {item['error']}\nCheck Instagram. I will NOT retry.")


def housekeeping(cfg, state, tg, now):
    for item in list(state["items"].values()):
        done = item["status"] in ("posted", "posted_dry", "dropped", "expired", "missed", "failed_post")
        age = now - sched_of(cfg, item)
        if done and item.get("r2_key") and age > timedelta(days=2):
            storage.delete(item["r2_key"])
            item["r2_key"] = None
        if age > timedelta(days=45):
            state["items"].pop(item["key"], None)
    issued = env("IG_TOKEN_ISSUED")
    if issued:
        try:
            days = (now.date() - datetime.fromisoformat(issued).date()).days
            last = state["notes"].get("token_reminder")
            if days >= 45 and (not last or (now.date() - datetime.fromisoformat(last).date()).days >= 4):
                tg.send_text(f"🔑 Your Instagram token is {days} days old and expires around day 60. Generate a new one in the Meta app and update the IG_ACCESS_TOKEN secret (and IG_TOKEN_ISSUED).")
                state["notes"]["token_reminder"] = now.date().isoformat()
        except ValueError:
            pass


# ---------- entry point ----------
def run_tick(cfg, state, tg, now, offline=False, poll=True):
    if poll:
        process_telegram(cfg, state, tg, now, offline)
    maybe_generate(cfg, state, tg, now, offline)
    expire_and_post(cfg, state, tg, now)
    housekeeping(cfg, state, tg, now)
    st.persist(state, "tick")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--generate-now", choices=["morning", "night", "both"], help="make videos right now (for testing)")
    ap.add_argument("--date", choices=["today", "tomorrow"], default="today")
    ap.add_argument("--offline", action="store_true", help="use the built-in sample scripts instead of calling Claude")
    ap.add_argument("--voice-samples", action="store_true", help="send voice samples to Telegram so you can pick one")
    a = ap.parse_args(argv)
    cfg = config.load()
    state = st.load()
    tg = Telegram()
    now = now_local(cfg)
    log.info("tick at %s (dry_run=%s)", now.isoformat(), dry_run())
    try:
        if a.voice_samples and env("ELEVENLABS_API_KEY"):
            samples, errors = tts.eleven_sample_voices(OUT / "voice_samples")
            if errors:
                uniq = list(dict.fromkeys(errors))[:4]
                tg.send_text("⚠️ ElevenLabs said:\n" + "\n".join(f"• {e}" for e in uniq))
            if not samples:
                tg.send_text("⚠️ No ElevenLabs voice samples could be made (reason above).")
                return
            for i, (label, vid, path) in enumerate(samples, 1):
                tg.send_audio(path, f"🎙 {i}. {label}\nvoice id: {vid}", title=f"{i}. {label.split(' - ')[0]}")
            tg.send_text("🎙 Those are the ElevenLabs voice samples. To use one: GitHub repo → Settings → "
                         "Secrets and variables → Actions → Variables → New variable, name ELEVEN_VOICE_ID, "
                         "value = that sample's voice id.")
            return
        if a.voice_samples:
            samples = tts.sample_voices(OUT / "voice_samples")
            for name, path in samples:
                tg.send_audio(path, f"🎙 {name.replace('hi-IN-', '')}", title=name.replace("hi-IN-", ""))
            tg.send_text("🎙 Those are the voice samples. Tell me which name sounds best (for example Chirp3-HD-Charon). "
                         "Then set it as google_voice in data/series.yaml.")
            return
        if a.generate_now:
            d = now.date() if a.date == "today" else (now + timedelta(days=1)).date()
            slots = SLOTS if a.generate_now == "both" else (a.generate_now,)
            process_telegram(cfg, state, tg, now, a.offline)
            generate_for(cfg, state, tg, d, slots, offline=a.offline, force=True)
            st.persist(state, "manual generate")
        else:
            run_tick(cfg, state, tg, now, offline=a.offline)
    except Exception as e:  # noqa
        log.error("tick crashed: %s\n%s", e, traceback.format_exc())
        try:
            tg.send_text(f"⚠️ The bot hit an error: {str(e)[:300]}")
        except Exception:
            pass
        st.persist(state, "tick (error)")
        sys.exit(1)


if __name__ == "__main__":
    main()
