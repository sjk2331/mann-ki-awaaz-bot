"""Script -> voice -> footage -> music -> finished MP4."""
from pathlib import Path

from . import music as music_mod
from . import pexels, tts, video


def make_video(cfg, state, script, workdir):
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    series = cfg["series"][script["series"]]
    voice, timeline, total, speech_end, notes = tts.synthesize(script["segments"], series, workdir)
    queries = list(script.get("visual_queries", [])) + list(series.get("visual_queries", []))
    clip, vid = pexels.fetch_clip(queries, workdir, set(state["used"]["pexels"]))
    if vid:
        state["used"]["pexels"] = (state["used"]["pexels"] + [vid])[-60:]
    notes["background"] = "stock footage" if clip else "generated"
    out = workdir / "video.mp4"
    video.render(cfg, series, script, timeline, voice, total, speech_end, clip, music_mod.pick(), out, workdir)
    return out, total, notes
