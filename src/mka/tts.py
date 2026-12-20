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


def _eleven(text, series, out, voice_id=None, prev_text=None, next_text=None):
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
        raise RuntimeError("elevenlabs tts: " + (_eleven_err(r) if r.status_code >= 400 else "empty audio"))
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


def _eleven_err(r):
    """Short readable ElevenLabs error, e.g. 'HTTP 402 payment_required: Free users cannot use library voices via the API'."""
    try:
        d = r.json().get("detail", r.json())
        if isinstance(d, dict):
            d = f"{d.get('status') or d.get('code') or ''}: {d.get('message') or d}"
    except Exception:
        d = r.text[:200]
    return mask(f"HTTP {r.status_code} {str(d)[:220]}", env("ELEVENLABS_API_KEY"))


def _eleven_library_voices(limit, errors):
    """Deep / calm male Hindi voices from the public Voice Library, most used first."""
    found, seen = [], set()
    for q in [{"search": "deep"}, {"descriptives": "deep"}, {"search": "calm"}, {"search": "narrat"}, {}]:
        params = {"language": "hi", "gender": "male", "page_size": 30, "sort": "usage_character_count_1y", **q}
        try:
            r = requests.get(f"{ELEVEN_API}/shared-voices", headers=_eleven_headers(), params=params, timeout=60)
        except Exception as e:  # noqa
            errors.append(f"voice library search: {mask(str(e)[:150], env('ELEVENLABS_API_KEY'))}")
            continue
        if r.status_code >= 400:
            errors.append(f"voice library search: {_eleven_err(r)}")
            break
        for v in r.json().get("voices", []):
            if v["voice_id"] not in seen:
                seen.add(v["voice_id"])
                found.append({**v, "source": "library"})
                if len(found) >= limit:
                    return found
    return found


def _eleven_account_voices(errors):
    """The account's own voices plus ElevenLabs' built-in voices (usable on every plan). Deep male ones first."""
    try:
        r = requests.get(f"{ELEVEN_API}/voices", headers=_eleven_headers(), timeout=60)
    except Exception as e:  # noqa
        errors.append(f"my voices list: {mask(str(e)[:150], env('ELEVENLABS_API_KEY'))}")
        return []
    if r.status_code >= 400:
        errors.append(f"my voices list: {_eleven_err(r)}")
        return []
    out = []
    for v in r.json().get("voices", []):
        labels = v.get("labels") or {}
        text = " ".join([v.get("name", ""), v.get("description") or "", *map(str, labels.values())]).lower()
        if labels.get("gender", "male") != "male":
            continue
        score = (("deep" in text) * 3 + ("hindi" in text or labels.get("language") == "hi" or "indian" in text) * 4
                 + ("calm" in text or "narrat" in text or "warm" in text) + (v.get("category") != "premade") * 2)
        out.append((score, {**v, "source": "mine" if v.get("category") != "premade" else "built-in"}))
    out.sort(key=lambda x: -x[0])
    return [v for _, v in out]


def eleven_sample_voices(workdir, limit=8):
    """Speak the same shayari with several deep male ElevenLabs voices so you can choose by ear.
    Returns ([(label, voice_id, path)], [error strings])."""
    if not env("ELEVENLABS_API_KEY"):
        raise RuntimeError("ELEVENLABS_API_KEY is not set")
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    series = {"eleven_speed": 0.9}
    out, errors = [], []

    def try_voices(voices, want):
        made = 0
        for v in voices:
            if made >= want:
                break
            vid, name = v["voice_id"], v.get("name", "voice")
            path = workdir / f"eleven_{vid}.mp3"
            try:
                _eleven(SAMPLE_TEXT, series, path, voice_id=vid)
            except Exception as e:  # noqa
                msg = str(e).replace("elevenlabs tts: ", "")[:220]
                errors.append(f"{v['source']} voice '{name}': {msg}")
                log.warning("eleven voice %s failed: %s", name, msg)
                if len(errors) >= 3 and made == 0 and v["source"] == "library":
                    break       # the same error each time (e.g. plan does not allow library voices) - stop spending
                continue
            desc = (v.get("description") or "").strip().replace("\n", " ")[:100]
            out.append((f"{name} ({v['source']})" + (f" - {desc}" if desc else ""), vid, path))
            made += 1

    try_voices(_eleven_library_voices(limit, errors), limit)
    if len(out) < 4:     # library voices missing or blocked: use the account's own and built-in voices
        try_voices(_eleven_account_voices(errors), 6)
    return out, errors
