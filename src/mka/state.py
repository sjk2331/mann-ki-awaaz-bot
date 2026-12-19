"""Tiny JSON state file kept in the repo (state/state.json)."""
import json
import os
import subprocess
from .util import ROOT, env, log

PATH = ROOT / "state" / "state.json"
EMPTY = {
    "telegram_offset": 0,
    "items": {},          # key "2026-12-20-night" -> item dict
    "msg_map": {},        # telegram message_id -> item key (for reply-to feedback)
    "used": {"verses": {}, "topics": {}, "pexels": []},
    "notes": {},
}


def load():
    if PATH.exists():
        s = json.loads(PATH.read_text(encoding="utf-8"))
        for k, v in EMPTY.items():
            s.setdefault(k, json.loads(json.dumps(v)))
        return s
    return json.loads(json.dumps(EMPTY))


def save(state):
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")


def persist(state, message="update state"):
    """Write the file and, inside GitHub Actions, commit + push it immediately.
    Called right before and right after a post so a crash can never cause a double post."""
    save(state)
    if not env("GITHUB_ACTIONS"):
        return
    try:
        def git(*a):
            subprocess.run(["git", *a], cwd=ROOT, check=True, capture_output=True, text=True)
        git("config", "user.name", "mka-bot")
        git("config", "user.email", "mka-bot@users.noreply.github.com")
        git("add", "state/state.json")
        diff = subprocess.run(["git", "diff", "--cached", "--quiet"], cwd=ROOT)
        if diff.returncode == 0:
            return
        git("commit", "-m", message)
        for _ in range(3):
            r = subprocess.run(["git", "pull", "--rebase", "-X", "theirs"], cwd=ROOT, capture_output=True, text=True)
            p = subprocess.run(["git", "push"], cwd=ROOT, capture_output=True, text=True)
            if p.returncode == 0:
                return
        log.error("git push failed: %s", p.stderr[-400:])
    except Exception as e:  # noqa
        log.error("could not commit state: %s", e)
