"""Hindi voice-over.
Engines, best first: ElevenLabs (used when ELEVENLABS_API_KEY is set and a voice id is chosen),
Google Cloud Text-to-Speech (when GOOGLE_TTS_API_KEY is set), Edge TTS (free), gTTS (last resort).
Each voiced line is spoken separately, then trimmed of silence, so caption timing is exact and pauses are ours to control."""
import asyncio
import base64
import json
from pathlib import Path

import requests

from .util import env, log, mask, retry, run

GOOGLE_URL = "https://texttospeech.googleapis.com/v1/text:synthesize"
ELEVEN_API = "https://api.elevenlabs.io/v1"
ELEVEN_MODEL = "eleven_multilingual_v2"
LEAD_IN = 0.6
END_CARD = 3.0
PAUSE = {"hook": 0.75, "meaning": 0.6, "closer": 0.5, "shlok": 0.0}
LINE_SHORT, LINE_LONG = 0.28, 0.62          # between the two lines of a couplet / after a couplet
TRIM = ("silenceremove=start_periods=1:start_threshold=-48dB:start_silence=0.04,areverse,"
        "silenceremove=start_periods=1:start_threshold=-48dB:start_silence=0.06,areverse")

SAMPLE_TEXT = ("रात के बारह बजे शहर सो जाता है,\nमेरा दिल फिर तेरी बातें दोहराता है।\n"
               "मैसेज लिखकर मिटा देता हूँ हर बार,\nजो कहना था, वो कहे बिना रह जाता है।")
SAMPLE_VOICES = ["hi-IN-Chirp3-HD-Charon", "hi-IN-Chirp3-HD-Algenib", "hi-IN-Chirp3-HD-Orus",
                 "hi-IN-Chirp3-HD-Enceladus", "hi-IN-Chirp3-HD-Umbriel", "hi-IN-Chirp3-HD-Alnilam",
                 "hi-IN-Neural2-B", "hi-IN-Neural2-C"]


def _duration(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)])
    return float(json.loads(out)["format"]["duration"])


def _fake(text, out):
    """Test mode: silent placeholder with a length proportional to the text."""
    d = max(1.3, 0.085 * len(text))
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=24000:cl=mono", "-t", f"{d:.2f}", "-q:a", "9", str(out)])


# ---------- engines ----------
def _google(text, series, out):
    key = env("GOOGLE_TTS_API_KEY")
    voice = series["google_voice"]
    lang = "-".join(voice.split("-")[:2])
    audio = {"audioEncoding": "MP3", "speakingRate": float(series.get("google_rate", 0.92))}
    if "Chirp" not in voice and series.get("google_pitch") is not None:   # Chirp voices do not accept pitch
        audio["pitch"] = float(series["google_pitch"])
    body = {"input": {"text": text}, "voice": {"languageCode": lang, "name": voice}, "audioConfig": audio}
    r = requests.post(GOOGLE_URL, params={"key": key}, json=body, timeout=60)
    try:
        j = r.json()
    except Exception:
        raise RuntimeError(f"google tts: HTTP {r.status_code}")
    if r.status_code >= 400 or "audioContent" not in j:
        raise RuntimeError(mask("google tts: " + str(j.get("error", j))[:300], key))
    Path(out).write_bytes(base64.b64decode(j["audioContent"]))


def _eleven_voice(series):
    """Series' own eleven_voice wins; otherwise the ELEVEN_VOICE_ID GitHub variable for male-voice series."""
    v = series.get("eleven_voice")
    if v:
        return v
    if series.get("voice_gender", "male") == "male":
        return env("ELEVEN_VOICE_ID")
    return None


def _eleven_headers():
    return {"xi-api-key": env("ELEVENLABS_API_KEY"), "Content-Type": "application/json"}


def _eleven_add_library_voice(voice_id, owner_id, name):
    """Copy a Voice Library voice into 'My Voices' so the API can use it."""
    key = env("ELEVENLABS_API_KEY")
    r = requests.post(f"{ELEVEN_API}/voices/add/{owner_id}/{voice_id}", headers=_eleven_headers(),
                      json={"new_name": f"MKA {name}"[:60]}, timeout=60)
    if r.status_code >= 400:
        raise RuntimeError(mask(f"elevenlabs add voice: HTTP {r.status_code} {r.text[:200]}", key))


def _eleven(text, series, out, voice_id=None, prev_text=None, next_text=None):
    key = env("ELEVENLABS_API_KEY")
    voice_id = voice_id or _eleven_voice(series)
    body = {
        "text": text,
        "model_id": series.get("eleven_model") or env("ELEVEN_MODEL") or ELEVEN_MODEL,
        "voice_settings": {
            "stability": float(series.get("eleven_stability", 0.45)),
            "similarity_boost": float(series.get("eleven_similarity", 0.8)),
            "style": float(series.get("eleven_style", 0.25)),
            "use_speaker_boost": True,
            "speed": float(series.get("eleven_speed", 0.9)),
        },
    }
    # Neighbouring lines keep the tone and flow continuous although each line is recorded on its own.
    if prev_text:
        body["previous_text"] = prev_text
    if next_text:
        body["next_text"] = next_text
    r = requests.post(f"{ELEVEN_API}/text-to-speech/{voice_id}", params={"output_format": "mp3_44100_128"},
                      headers=_eleven_headers(), json=body, timeout=90)
    if r.status_code >= 400 or len(r.content) < 1500:
        raise RuntimeError(mask(f"elevenlabs tts: HTTP {r.status_code} {r.text[:300]}", key))
    Path(out).write_bytes(r.content)


async def _edge_async(text, voice, rate, pitch, out):
    import edge_tts
    await edge_tts.Communicate(text, voice, rate=rate, pitch=pitch).save(str(out))


def _edge(text, series, out):
    asyncio.run(_edge_async(text, series["voice"], series["rate"], series["pitch"], out))
    if Path(out).stat().st_size < 1500:
        raise RuntimeError("edge-tts produced an empty file")


def _speak(text, series, out, notes, prev_text=None, next_text=None):
    if env("FAKE_TTS"):
        _fake(text, out)
        return
    pref = (env("TTS_ENGINE") or "auto").lower()
    chain = []
    if pref in ("auto", "eleven", "elevenlabs") and env("ELEVENLABS_API_KEY") and _eleven_voice(series):
        chain.append(("elevenlabs", lambda: _eleven(text, series, out, prev_text=prev_text, next_text=next_text)))
    if pref in ("auto", "google") and env("GOOGLE_TTS_API_KEY") and series.get("google_voice"):
        chain.append(("google", lambda: _google(text, series, out)))
    chain.append(("edge", lambda: _edge(text, series, out)))
    for name, fn in chain:
        try:
            retry(fn, tries=3, delay=4, what=f"{name} tts")
            notes["voice_engine"] = name
            if name != chain[0][0]:
                notes["fallback_voice"] = True
            return
        except Exception as e:  # noqa
            log.warning("%s TTS failed: %s", name, str(e)[:200])
    log.warning("all main voices failed, using gTTS")
    from gtts import gTTS
    gTTS(text, lang="hi").save(str(out))
    notes["voice_engine"] = "gtts"
    notes["fallback_voice"] = True


def _to_wav(src, dst, trim):
    run(["ffmpeg", "-y", "-i", str(src)] + (["-af", TRIM] if trim else []) + [str(dst)])
    d = _duration(dst)
    if trim and d < 0.25:      # trimming removed (almost) everything - keep the untrimmed audio
        run(["ffmpeg", "-y", "-i", str(src), str(dst)])
        d = _duration(dst)
    return d


def synthesize(segments, series, workdir):
    """Return (voice_wav_path, timeline, total_seconds, speech_end, notes).
    timeline[i] = {start, end, gap}: captions show start..end, `gap` is the pause that follows."""
    workdir = Path(workdir)
    notes = {}
    n_lines = sum(1 for s in segments if s["kind"] == "line")
    line_i = 0
    t = LEAD_IN
    timeline, clips = [], []
    voiced = [k for k, s in enumerate(segments) if s["voiced"]]
    for i, seg in enumerate(segments):
        if seg["voiced"]:
            raw = workdir / f"seg{i:02d}.mp3"
            pos = voiced.index(i)
            prev_text = segments[voiced[pos - 1]]["text"] if pos > 0 else None
            next_text = segments[voiced[pos + 1]]["text"] if pos + 1 < len(voiced) else None
            _speak(seg["text"], series, raw, notes, prev_text=prev_text, next_text=next_text)
            wav = workdir / f"seg{i:02d}.wav"
            dur = _to_wav(raw, wav, trim=not env("FAKE_TTS"))
            clips.append((wav, t))
        else:
            dur = float(seg.get("hold", 4.0))
        if seg["kind"] == "line":
            gap = LINE_LONG if (line_i % 2 == 1 or line_i == n_lines - 1) else LINE_SHORT
            line_i += 1
        else:
            gap = PAUSE.get(seg["kind"], 0.5)
        timeline.append({"start": round(t, 3), "end": round(t + dur, 3), "gap": gap})
        t += dur + gap
    speech_end = timeline[-1]["end"]
    total = round(speech_end + 0.4 + END_CARD, 2)
    wav = workdir / "voice.wav"
    cmd = ["ffmpeg", "-y"]
    for clip, _ in clips:
        cmd += ["-i", str(clip)]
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


def sample_voices(workdir, voices=None):
    """Speak the same shayari with several Google voices so you can choose by ear."""
    if not env("GOOGLE_TTS_API_KEY"):
        raise RuntimeError("GOOGLE_TTS_API_KEY is not set")
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    out = []
    for v in (voices or SAMPLE_VOICES):
        path = workdir / f"sample_{v}.mp3"
        try:
            _google(SAMPLE_TEXT, {"google_voice": v, "google_rate": 0.92, "google_pitch": -2.0}, path)
            out.append((v, path))
        except Exception as e:  # noqa
            log.warning("voice %s failed: %s", v, str(e)[:160])
    return out


def _eleven_find_voices(limit=8):
    """Deep / calm male Hindi voices from the ElevenLabs Voice Library, most used first."""
    key = env("ELEVENLABS_API_KEY")
    found, seen = [], set()
    queries = [{"search": "deep"}, {"descriptives": "deep"}, {"search": "calm"}, {"search": "narrat"}, {}]
    for q in queries:
        params = {"language": "hi", "gender": "male", "page_size": 30, "sort": "usage_character_count_1y", **q}
        try:
            r = requests.get(f"{ELEVEN_API}/shared-voices", headers=_eleven_headers(), params=params, timeout=60)
            r.raise_for_status()
            voices = r.json().get("voices", [])
        except Exception as e:  # noqa
            log.warning("voice library search %s failed: %s", q, mask(str(e)[:200], key))
            continue
        for v in voices:
            if v["voice_id"] in seen:
                continue
            seen.add(v["voice_id"])
            found.append(v)
            if len(found) >= limit:
                return found
    return found


def eleven_sample_voices(workdir, limit=8):
    """Speak the same shayari with several deep male Hindi ElevenLabs voices so you can choose by ear.
    Returns [(label, voice_id, path)]."""
    if not env("ELEVENLABS_API_KEY"):
        raise RuntimeError("ELEVENLABS_API_KEY is not set")
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    series = {"eleven_speed": 0.9}
    out = []
    for v in _eleven_find_voices(limit):
        vid, name = v["voice_id"], v.get("name", "voice")
        path = workdir / f"eleven_{vid}.mp3"
        try:
            try:
                _eleven(SAMPLE_TEXT, series, path, voice_id=vid)
            except RuntimeError:
                # Library voices sometimes have to be added to "My Voices" first.
                _eleven_add_library_voice(vid, v.get("public_owner_id"), name)
                _eleven(SAMPLE_TEXT, series, path, voice_id=vid)
            desc = (v.get("description") or "").strip().replace("\n", " ")[:120]
            out.append((f"{name}" + (f" - {desc}" if desc else ""), vid, path))
        except Exception as e:  # noqa
            log.warning("eleven voice %s failed: %s", name, str(e)[:200])
    return out
