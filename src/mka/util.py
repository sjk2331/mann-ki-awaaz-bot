import logging, os, shutil, subprocess, time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
log = logging.getLogger("mka")
if not log.handlers:
    h = logging.StreamHandler()
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
    log.addHandler(h)
    log.setLevel(logging.INFO)


def env(name, default=None):
    v = os.getenv(name)
    return v if v not in (None, "") else default


def dry_run():
    """Posting is OFF until DRY_RUN is set to the word false."""
    return (env("DRY_RUN", "true") or "true").strip().lower() != "false"


def now_local(cfg):
    tz = ZoneInfo(cfg["timezone"])
    override = env("MKA_NOW")  # used by tests: 2026-12-19T19:05:00
    if override:
        return datetime.fromisoformat(override).replace(tzinfo=tz)
    return datetime.now(tz)


def run(cmd, **kw):
    """Run a command; on failure raise with the useful tail of stderr."""
    p = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if p.returncode != 0:
        tail = (p.stderr or p.stdout or "")[-1800:]
        raise RuntimeError(f"command failed ({cmd[0]}): {tail}")
    return p.stdout


def retry(fn, tries=3, delay=4, what="operation"):
    last = None
    for i in range(1, tries + 1):
        try:
            return fn()
        except Exception as e:  # noqa
            last = e
            log.warning("%s failed (try %d/%d): %s", what, i, tries, str(e)[:300])
            if i < tries:
                time.sleep(delay * i)
    raise last


def mask(text, *secrets):
    s = str(text)
    for sec in secrets:
        if sec:
            s = s.replace(sec, "***")
    return s


def ensure_system_deps():
    """In GitHub Actions, install ffmpeg + Devanagari fonts if missing."""
    need = []
    if not shutil.which("ffmpeg"):
        need.append("ffmpeg")
    fonts = subprocess.run(["fc-list", ":lang=hi", "family"], capture_output=True, text=True).stdout
    if "Noto Sans Devanagari" not in fonts:
        need.append("fonts-noto-core")
    if need and env("GITHUB_ACTIONS"):
        log.info("installing system packages: %s", need)
        run(["sudo", "apt-get", "update", "-qq"])
        run(["sudo", "apt-get", "install", "-y", "-qq"] + need)
    elif need:
        log.warning("missing system packages (install them): %s", need)
