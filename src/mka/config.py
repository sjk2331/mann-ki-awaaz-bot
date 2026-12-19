import json
import yaml
from .util import ROOT


def load():
    cfg = yaml.safe_load((ROOT / "config.yaml").read_text(encoding="utf-8"))
    cfg["series"] = yaml.safe_load((ROOT / "data/series.yaml").read_text(encoding="utf-8"))
    verses = json.loads((ROOT / "data/gita_verses.json").read_text(encoding="utf-8"))
    cfg["verses"] = {v["id"]: v for v in verses}
    return cfg
