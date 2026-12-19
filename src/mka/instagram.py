"""Publish a Reel with the Instagram API (Instagram Login). Needs a professional account,
a token with content-publish permission, and a PUBLIC video URL."""
import time

import requests

from .util import env, log, mask

GRAPH = env("IG_GRAPH_BASE", "https://graph.instagram.com/v21.0")


class IGError(RuntimeError):
    pass


def _check(r, token):
    try:
        j = r.json()
    except Exception:
        raise IGError(f"HTTP {r.status_code}: {mask(r.text[:200], token)}")
    if r.status_code >= 400 or "error" in j:
        raise IGError(mask(str(j.get("error", j))[:400], token))
    return j


def publish_reel(video_url, caption, poll_seconds=15, max_wait=900):
    uid, token = env("IG_USER_ID"), env("IG_ACCESS_TOKEN")
    if not uid or not token:
        raise IGError("IG_USER_ID and IG_ACCESS_TOKEN must be set")
    j = _check(requests.post(f"{GRAPH}/{uid}/media", data={
        "media_type": "REELS", "video_url": video_url, "caption": caption[:2150],
        "share_to_feed": "true", "access_token": token}, timeout=60), token)
    cid = j["id"]
    waited = 0
    while True:
        s = _check(requests.get(f"{GRAPH}/{cid}", params={"fields": "status_code,status", "access_token": token}, timeout=30), token)
        code = s.get("status_code")
        log.info("instagram container %s status %s", cid, code)
        if code == "FINISHED":
            break
        if code in ("ERROR", "EXPIRED"):
            raise IGError(f"container {code}: {s.get('status')}")
        waited += poll_seconds
        if waited > max_wait:
            raise IGError("timed out waiting for Instagram to process the video")
        time.sleep(poll_seconds)
    pub = _check(requests.post(f"{GRAPH}/{uid}/media_publish", data={"creation_id": cid, "access_token": token}, timeout=60), token)
    media_id = pub["id"]
    link = None
    try:
        info = _check(requests.get(f"{GRAPH}/{media_id}", params={"fields": "permalink", "access_token": token}, timeout=30), token)
        link = info.get("permalink")
    except Exception:
        pass
    return media_id, link
