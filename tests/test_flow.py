"""End-to-end logic test with fake Telegram / R2 / Instagram. Run:  python3 tests/test_flow.py"""
import os, sys, tempfile, shutil
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ["MKA_SKIP_REVIEW"] = "1"; os.environ["R2_BUCKET"] = "test"
from mka import config, tick, state as st, storage, instagram, pipeline, scriptgen

tmp = Path(tempfile.mkdtemp())
st.PATH = tmp / "state.json"
tick.OUT = tmp / "out"


class FakeTG:
    chat_id = "42"
    def __init__(self):
        self.sent, self.texts, self.cleared, self.queue, self.answers, self.mid = [], [], [], [], [], 100
    def send_video(self, path, caption, buttons=None, **kw):
        assert Path(path).exists()
        self.mid += 1
        self.sent.append({"mid": self.mid, "caption": caption, "buttons": buttons})
        return {"message_id": self.mid}
    def send_text(self, text, buttons=None):
        self.texts.append(text); self.mid += 1; return {"message_id": self.mid}
    def get_updates(self, offset):
        out = [u for u in self.queue if u["update_id"] >= offset]
        return out
    def answer_callback(self, i, text=""): self.answers.append(text)
    def clear_buttons(self, mid): self.cleared.append(mid)

_uid = [0]
def cb(data):
    _uid[0] += 1
    return {"update_id": _uid[0], "callback_query": {"id": f"cb{_uid[0]}", "data": data, "message": {"chat": {"id": 42}}}}
def msg(text, reply_to=None):
    _uid[0] += 1
    m = {"chat": {"id": 42}, "text": text}
    if reply_to: m["reply_to_message"] = {"message_id": reply_to}
    return {"update_id": _uid[0], "message": m}

# fakes
uploads, deleted, posts = [], [], []
storage.upload = lambda p, k: (uploads.append(k), f"https://cdn.example/{k}")[1]
storage.delete = lambda k: deleted.append(k)
def fake_publish(url, caption):
    posts.append((url, caption)); return "17890000", "https://instagram.com/reel/abc"
instagram.publish_reel = fake_publish
import subprocess
def fake_make(cfg, state, script, workdir):
    Path(workdir).mkdir(parents=True, exist_ok=True)
    out = Path(workdir) / "video.mp4"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=180x320:d=1", str(out)], check=True)
    return out, 25.0, {}
pipeline.make_video = fake_make

cfg = config.load(); state = st.load(); tg = FakeTG()
def at(iso):
    return tick.datetime.fromisoformat(iso).replace(tzinfo=tick.ZoneInfo(cfg["timezone"]))

# 1) 18:55 -> nothing generated yet
os.environ["DRY_RUN"] = "true"
tick.run_tick(cfg, state, tg, at("2026-12-19T18:55:00"), offline=True)
assert not tg.sent, "should not generate before 19:00"

# 2) 19:05 Saturday -> generates Sunday morning + night (papa series)
tick.run_tick(cfg, state, tg, at("2026-12-19T19:05:00"), offline=True)
assert len(tg.sent) == 2, tg.sent
keys = sorted(state["items"])
assert keys == ["2026-12-20-morning", "2026-12-20-night"], keys
assert all(i["status"] == "pending" and i["series"] == "papa" for i in state["items"].values())
assert len(uploads) == 2
morning, night = state["items"]["2026-12-20-morning"], state["items"]["2026-12-20-night"]
print("OK generate: 2 pending items, buttons:", [b["callback_data"] for b in tg.sent[0]["buttons"][0]])

# 3) running again must not duplicate
tick.run_tick(cfg, state, tg, at("2026-12-19T19:20:00"), offline=True)
assert len(tg.sent) == 2

# 4) approve night; revise morning with notes; stale button ignored
night_v = night["version"]
tg.queue += [cb(f"a|2026-12-20-night|{night_v}"),
             msg("hook thoda naram karo", reply_to=morning["tg_message_id"])]
tick.run_tick(cfg, state, tg, at("2026-12-19T19:30:00"), offline=True)
assert night["status"] == "approved"
assert morning["version"] == 2 and morning["status"] == "pending", morning
assert len(tg.sent) == 3
tg.queue += [cb("a|2026-12-20-morning|1")]  # old version button
tick.run_tick(cfg, state, tg, at("2026-12-19T19:40:00"), offline=True)
assert morning["status"] == "pending" and "old version" in " ".join(tg.answers).lower()
print("OK approve / revise / stale-button")

# 5) approve morning v2 and run the morning slot in DRY RUN -> nothing published
tg.queue += [cb("a|2026-12-20-morning|2")]
tick.run_tick(cfg, state, tg, at("2026-12-19T21:00:00"), offline=True)
assert morning["status"] == "approved"
tick.run_tick(cfg, state, tg, at("2026-12-20T07:35:00"), offline=True)
assert morning["status"] == "posted_dry" and not posts
assert any("DRY RUN" in t for t in tg.texts)
print("OK dry run does not publish")

# 6) night slot, live mode -> published once, and not again
os.environ["DRY_RUN"] = "false"
tick.run_tick(cfg, state, tg, at("2026-12-20T22:31:00"), offline=True)
assert night["status"] == "posted" and len(posts) == 1, (night["status"], posts)
tick.run_tick(cfg, state, tg, at("2026-12-20T22:46:00"), offline=True)
assert len(posts) == 1
print("OK live post once:", posts[0][0])

# 7) unapproved slot expires; late approval is missed; generation for next day happens at 19:00
tick.run_tick(cfg, state, tg, at("2026-12-20T19:10:00"), offline=True)   # generate Monday
mon_m = state["items"]["2026-12-21-morning"]; mon_n = state["items"]["2026-12-21-night"]
assert mon_m["series"] == "geeta" and mon_n["series"] == "baje12"
tick.run_tick(cfg, state, tg, at("2026-12-21T07:40:00"), offline=True)
assert mon_m["status"] == "expired"
tg.queue += [cb(f"a|2026-12-21-night|{mon_n['version']}")]
tick.run_tick(cfg, state, tg, at("2026-12-22T02:00:00"), offline=True)   # approve far too late
tick.run_tick(cfg, state, tg, at("2026-12-22T02:20:00"), offline=True)
assert mon_n["status"] in ("missed", "pending", "expired") and len(posts) == 1
print("OK expiry/late handling:", mon_m["status"], mon_n["status"])

# 8) Instagram error retry, then give up after 3
os.environ["DRY_RUN"] = "false"
def failing(url, caption): raise instagram.IGError("boom")
instagram.publish_reel = failing
tick.run_tick(cfg, state, tg, at("2026-12-21T19:05:00"), offline=True)   # generate Tuesday
tue_n = state["items"]["2026-12-22-night"]
tg.queue += [cb(f"a|2026-12-22-night|{tue_n['version']}")]
for t in ("2026-12-21T19:30:00", "2026-12-22T22:31:00", "2026-12-22T22:46:00", "2026-12-22T23:01:00", "2026-12-22T23:16:00"):
    tick.run_tick(cfg, state, tg, at(t), offline=True)
assert tue_n["status"] == "failed_post" and tue_n["post_attempts"] == 3, (tue_n["status"], tue_n["post_attempts"])
print("OK Instagram failure: retried 3 times then stopped")

# 9) /status works; unknown chat ignored
tg.queue += [msg("/status"), {"update_id": 9999, "message": {"chat": {"id": 7}, "text": "hi"}}]
n = len(tg.texts)
tick.run_tick(cfg, state, tg, at("2026-12-22T23:20:00"), offline=True)
assert any("Status" in t for t in tg.texts[n:])
print("ALL TESTS PASSED")
shutil.rmtree(tmp, ignore_errors=True)
