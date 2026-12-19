"""Hindi voice-over. Edge TTS first (free, natural), gTTS as a clearly-worse fallback.
Each voiced line is spoken separately so caption timing is exact."""
import asyncio
import json
from pathlib import Path

from .util import env, log, retry, run

PAUSE_AFTER = {"hook": 0.95, "meaning": 0.8, "line": 0.55, "closer": 0.5, "shlok": 0.0}
LEAD_IN = 0.7
END_CARD = 3.0


def _duration(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)])
    return float(json.loads(out)["format"]["duration"])


def _fake(text, out):
    """Test mode: silent placeholder with a length proportional to the text."""
    d = max(1.3, 0.085 * len(text))
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"anullsrc=r=24000:cl=mono", "-t", f"{d:.2f}", "-q:a", "9", str(out)])


async def _edge(text, voice, rate, pitch, out):
    import edge_tts
    await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(str(out))


def _speak(text, series, out, state_note):
    if env("FAKE_TTS"):
        _fake(text, out)
        return
    def edge():
        asyncio.run(_edge(text, series["voice"], series["rate"], series["pitch"], out))
        if Path(out).stat().st_size < 1500:
            raise RuntimeError("edge-tts produced an empty file")
    try:
        retry(edge, tries=3, delay=5, what="edge-tts")
    except Exception as e:  # noqa
        log.warning("Edge TTS failed, using gTTS fallback: %s", str(e)[:200])
        from gtts import gTTS
        gTTS(text, lang="hi").save(str(out))
        state_note["fallback_voice"] = True


def synthesize(segments, series, workdir):
    """Return (voice_wav_path, timeline, total_seconds, notes).
    timeline[i] = {start, end} for segment i (captions show start..end)."""
    workdir = Path(workdir)
    notes = {}
    t = LEAD_IN
    timeline, clips = [], []
    for i, seg in enumerate(segments):
        if seg["voiced"]:
            mp3 = workdir / f"seg{i:02d}.mp3"
            _speak(seg["text"], series, mp3, notes)
            dur = _duration(mp3)
            clips.append((mp3, t))
        else:
            dur = float(seg.get("hold", 4.0))
        timeline.append({"start": round(t, 3), "end": round(t + dur, 3)})
        t += dur + PAUSE_AFTER.get(seg["kind"], 0.5)
    speech_end = timeline[-1]["end"]
    total = round(speech_end + 0.4 + END_CARD, 2)
    wav = workdir / "voice.wav"
    cmd = ["ffmpeg", "-y"]
    for mp3, _ in clips:
        cmd += ["-i", str(mp3)]
    cmd += ["-f", "lavfi", "-t", str(total), "-i", "anullsrc=r=44100:cl=stereo"]
    n = len(clips)
    parts = [f"[{k}:a]aresample=44100,pan=stereo|c0=c0|c1=c0,adelay={int(st*1000)}|{int(st*1000)}[a{k}]"
             for k, (_, st) in enumerate(clips)]
    labels = "".join(f"[a{k}]" for k in range(n)) + f"[{n}:a]"
    parts.append(f"{labels}amix=inputs={n+1}:normalize=0:duration=longest[mix]")
    parts.append("[mix]bass=g=3:f=140[out]")   # warmer, deeper voice
    cmd += ["-filter_complex", ";".join(parts), "-map", "[out]", "-t", str(total), str(wav)]
    run(cmd)
    return wav, timeline, total, speech_end, notes
