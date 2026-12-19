"""Optional stock footage from Pexels (free key). Falls back to a generated animated background."""
import random
from pathlib import Path

import requests

from .util import env, log


def fetch_clip(queries, workdir, used_ids):
    key = env("PEXELS_API_KEY")
    if not key:
        return None, None
    random.shuffle(queries)
    for q in queries:
        try:
            r = requests.get("https://api.pexels.com/videos/search",
                             headers={"Authorization": key},
                             params={"query": q, "orientation": "portrait", "size": "medium", "per_page": 20},
                             timeout=30)
            r.raise_for_status()
            vids = [v for v in r.json().get("videos", []) if v["id"] not in used_ids and v.get("duration", 0) >= 6]
            random.shuffle(vids)
            for v in vids:
                files = [f for f in v["video_files"] if f.get("height", 0) > f.get("width", 0) and f.get("width", 0) >= 720]
                files.sort(key=lambda f: abs(f["width"] - 1080))
                if not files:
                    continue
                out = Path(workdir) / f"clip_{v['id']}.mp4"
                with requests.get(files[0]["link"], stream=True, timeout=90) as dl:
                    dl.raise_for_status()
                    with open(out, "wb") as fh:
                        for chunk in dl.iter_content(1 << 20):
                            fh.write(chunk)
                return out, v["id"]
        except Exception as e:  # noqa
            log.warning("pexels query '%s' failed: %s", q, str(e)[:150])
    return None, None
