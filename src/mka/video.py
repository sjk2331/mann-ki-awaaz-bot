"""Build the 9:16 Reel with ffmpeg: background + brand logo + Devanagari captions (ASS/libass) + voice + ducked music."""
from pathlib import Path

from .util import ROOT, run


def _bgr(hexcol):
    h = hexcol.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H00{b}{g}{r}".upper().replace("&H00", "&H00")


def _t(sec):
    sec = max(0.0, sec)
    cs = int(round(sec * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, c = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{c:02d}"


def _esc(text):
    return text.replace("{", "(").replace("}", ")").replace("\n", "\\N")


def build_ass(cfg, series, script, timeline, speech_end, total, path):
    font = cfg["video"]["font"]
    accent = _bgr(series["accent"])
    ivory, gold, black = "&H00D7EBF5", "&H006BD3FF", "&H00000000"
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Hook,{font},80,{gold},{gold},{black},&H90000000,1,0,0,0,100,100,0,0,1,4,2,5,110,110,0,1
Style: Line,{font},74,{ivory},{ivory},{black},&H90000000,0,0,0,0,100,100,0,0,1,4,2,5,110,110,0,1
Style: Closer,{font},72,{gold},{gold},{black},&H90000000,1,0,0,0,100,100,0,0,1,4,2,5,110,110,0,1
Style: Shlok,{font},56,{accent},{accent},{black},&H90000000,1,0,0,0,100,100,0,0,1,4,2,5,120,120,0,1
Style: Ref,{font},42,{ivory},{ivory},{black},&H90000000,0,0,0,0,100,100,0,0,1,3,1,5,110,110,0,1
Style: Brand,{font},96,{gold},{gold},{black},&H90000000,1,0,0,0,100,100,0,0,1,4,2,5,110,110,0,1
Style: Small,{font},44,{accent},{accent},{black},&H90000000,0,0,0,0,100,100,0,0,1,3,1,5,110,110,0,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    ev = []

    def add(start, end, style, text, x=540, y=880, pop=True, fade=(300, 300)):
        anim = r"\fscx93\fscy93\t(0,450,\fscx100\fscy100)" if pop else ""
        ev.append(f"Dialogue: 0,{_t(start)},{_t(end)},{style},,0,0,0,,"
                  f"{{\\an5\\pos({x},{y})\\fad({fade[0]},{fade[1]}){anim}}}{_esc(text)}")

    segs = script["segments"]
    for seg, tl in zip(segs, timeline):
        s, e = tl["start"], tl["end"] + min(0.35, max(0.05, tl.get("gap", 0.5) - 0.05))
        k = seg["kind"]
        if k == "hook":
            add(s, e, "Hook", seg["text"])
            add(s, min(e, s + 3.2), "Small", script["name_hi"], y=330, pop=False)
        elif k == "shlok":
            add(s, e, "Shlok", seg["text"], y=800)
            add(s + 0.4, e, "Ref", seg["ref"], y=1120, pop=False)
        elif k == "closer":
            add(s, e, "Closer", seg["text"])
        else:
            add(s, e, "Line", seg["text"])
    es = speech_end + 0.45
    add(es, total, "Brand", cfg["brand_name_hi"], y=800)
    add(es + 0.15, total, "Line", cfg["handle"], y=950, pop=False)
    add(es + 0.3, total, "Small", cfg["brand_tagline_hi"], y=1050, pop=False)
    add(es + 0.5, total, "Small", "फ़ॉलो करें ❤", y=1150, pop=False)
    Path(path).write_text(head + "\n".join(ev) + "\n", encoding="utf-8")


def make_still(path, accent_hex, seed=1):
    """Generated background: dark gradient with a soft glow and slow bokeh."""
    import numpy as np
    from PIL import Image, ImageDraw, ImageFilter
    w, h = 1080, 1920
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:h, 0:w]
    d = np.sqrt(((xx - w * 0.5) / w) ** 2 + ((yy - h * 0.40) / h) ** 2)
    g = np.clip(1 - d * 2.1, 0, 1) ** 2.2
    hx = accent_hex.lstrip("#")
    glow = np.array([int(hx[i:i + 2], 16) for i in (0, 2, 4)], float)
    base = np.array([9, 8, 13], float)
    img = base[None, None, :] + (glow * 0.30)[None, None, :] * g[..., None]
    img += rng.normal(0, 1.6, (h, w, 1))
    im = Image.fromarray(np.clip(img, 0, 255).astype("uint8")).convert("RGBA")
    layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    dr = ImageDraw.Draw(layer)
    for _ in range(16):
        r = int(rng.integers(18, 70))
        x, y = int(rng.integers(0, w)), int(rng.integers(100, int(h * 0.75)))
        a = int(rng.integers(14, 38))
        dr.ellipse([x - r, y - r, x + r, y + r], fill=(int(glow[0]), int(glow[1]), int(glow[2]), a))
    layer = layer.filter(ImageFilter.GaussianBlur(14))
    Image.alpha_composite(im, layer).convert("RGB").save(path, "PNG")


def render(cfg, series, script, timeline, voice_wav, total, speech_end, bg_clip, music, out_path, workdir):
    workdir = Path(workdir)
    vcfg = cfg["video"]
    ass = workdir / "subs.ass"
    build_ass(cfg, series, script, timeline, speech_end, total, ass)
    cmd = ["ffmpeg", "-y"]
    if bg_clip:
        cmd += ["-stream_loop", "-1", "-i", str(bg_clip)]
        vbg = ("[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30,"
               "eq=brightness=-0.10:saturation=0.8:contrast=1.05,vignette=PI/4.5,"
               "drawbox=x=0:y=0:w=iw:h=ih:color=black@0.42:t=fill[bg]")
    else:
        still = workdir / "bg.png"
        make_still(still, series["accent"], seed=abs(hash(script["series"] + str(total))) % 10000)
        cmd += ["-loop", "1", "-framerate", "30", "-i", str(still)]
        vbg = ("[0:v]scale=1080:1920,zoompan=z='1+0.00022*on':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
               "d=1:s=1080x1920:fps=30,setsar=1[bg]")
    cmd += ["-i", str(voice_wav), "-i", str(ROOT / "assets/logo.png"), "-stream_loop", "-1", "-i", str(music)]
    mv = vcfg.get("music_volume", 0.2)
    fo = max(0.0, total - 2.5)
    fc = ";".join([
        vbg,
        "[2:v]scale=130:-1,format=rgba,colorchannelmixer=aa=0.9[logo]",
        "[bg][logo]overlay=(W-w)/2:85[v1]",
        "[v1]ass=subs.ass:shaping=complex[vout]",
        "[1:a]asplit=2[vo1][vo2]",
        f"[3:a]volume={mv},atrim=0:{total},afade=t=in:st=0:d=2,afade=t=out:st={fo}:d=2.5[mus]",
        "[mus][vo1]sidechaincompress=threshold=0.02:ratio=6:attack=20:release=500[duck]",
        "[vo2][duck]amix=inputs=2:normalize=0,loudnorm=I=-15:TP=-1.5:LRA=11[aout]",
    ])
    cmd += ["-filter_complex", fc, "-map", "[vout]", "-map", "[aout]", "-t", str(total),
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p", "-r", "30",
            "-c:a", "aac", "-b:a", "192k", "-ar", "44100", "-movflags", "+faststart", str(out_path)]
    run(cmd, cwd=str(workdir))
    return out_path
