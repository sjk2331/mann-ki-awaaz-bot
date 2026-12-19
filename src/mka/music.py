"""Background music. Uses your own files in assets/music/ if present,
otherwise generates a soft tanpura-like ambient drone so every video has music out of the box."""
import random
from pathlib import Path

from .util import ROOT, run, log

MUSIC_DIR = ROOT / "assets" / "music"
GEN_DIR = MUSIC_DIR / "_generated"
EXT = {".mp3", ".wav", ".m4a", ".ogg"}

DRONES = {
    "sa_pa": (146.83, 220.0, 293.66, 440.0),
    "sa_ma": (130.81, 174.61, 261.63, 392.0),
    "re_pa": (164.81, 246.94, 329.63, 493.88),
}


def _make(name, f, out):
    a, b, c, d = f
    expr = (f"0.14*sin(2*PI*{a}*t)+0.10*sin(2*PI*{b}*t)+0.08*sin(2*PI*{c}*t)+0.04*sin(2*PI*{d}*t)"
            f"+0.03*sin(2*PI*{a*1.004}*t)")
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"aevalsrc='{expr}':s=44100:d=75:c=stereo",
         "-af", "tremolo=f=0.11:d=0.35,lowpass=f=1100,aecho=0.8:0.6:700|1150:0.35|0.25,volume=0.9",
         "-q:a", "4", str(out)])


def ensure_generated():
    GEN_DIR.mkdir(parents=True, exist_ok=True)
    for name, f in DRONES.items():
        out = GEN_DIR / f"drone_{name}.mp3"
        if not out.exists():
            log.info("generating ambient music %s", name)
            _make(name, f, out)


def pick():
    own = [p for p in MUSIC_DIR.glob("*") if p.suffix.lower() in EXT]
    if own:
        return random.choice(own)
    ensure_generated()
    return random.choice(sorted(GEN_DIR.glob("*.mp3")))
