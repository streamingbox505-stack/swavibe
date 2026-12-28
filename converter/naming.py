"""Kutambua jina, DJ, season, episode na part. Ukiwa na shaka: needs_review."""
import json, pathlib, re
from .util import sha

DJS = sorted(json.loads((pathlib.Path(__file__).parent / "djs.json").read_text()), key=len, reverse=True)
EXT = re.compile(r"\.(mp4|m4v|mkv|avi|mpe?g|mov|ts|webm|wmv|flv|3gp|m3u8)$", re.I)
SERIES_DIR = re.compile(r"\b(series|seasons?|tamthilia)\b", re.I)

def _take(pattern, text):
    m = re.search(pattern, text, re.I)
    return (m, (text[:m.start()] + " " + text[m.end():])) if m else (None, text)

def parse(name, folder_path="", override=None):
    text = re.sub(r"[._]+", " ", EXT.sub("", name))
    dj = ""
    for known in DJS:
        m, rest = _take(rf"\(?\b{re.escape(known)}\b\)?", text)
        if m:
            dj, text = known, rest
            break
    text = re.sub(r"\[\s*\]|\(\s*\)", " ", text)
    season = episode = part = None
    reason = None
    series = bool(SERIES_DIR.search(folder_path))

    m, text = _take(r"\bS(\d{1,2})\s*E(\d{1,4})([A-C])?\b", text)
    if m:
        season, episode, series = int(m[1]), int(m[2]), True
        part = m[3]
    m, text = _take(r"\b(?:season|msimu)\s*(\d{1,2})\b|\bS(\d{1,2})\b", text)
    if m:
        season, series = int(m[1] or m[2]), True
    elif season is None:
        f = re.search(r"\b(?:season|msimu)\s*(\d{1,2})\b", folder_path, re.I)
        season = int(f[1]) if f else None
    if episode is None:
        m, text = _take(r"\b(?:episode|ep|sehemu(?:\s+ya)?)\s*[-#]?\s*(\d{1,4})\s*([A-C])?\b", text)
        if m:
            episode, part, series = int(m[1]), m[2], True
    m, text = _take(r"\bpart\s*(\d{1,2}|[A-C])\b", text)
    if m:
        part = m[1]
    text = re.sub(r"[-–_ ]+$", "", " ".join(text.split()))
    if episode is None:
        m = re.search(r"(?:^|\s|-)(\d{1,3})\s*([A-C])$", text, re.I)          # "12A"
        if m:
            episode, part, series = int(m[1]), m[2], True
            text = text[:m.start()]
        elif series:
            m = re.search(r"(?:^|\s|-)(\d{1,3})$", text)                     # "... 12"
            if m:
                before = text[:m.start()]
                if re.search(r"\d\s*(-|to)\s*$|(?:^|\s)\d{1,3}$", before):
                    reason = "namba nyingi/range; episode haijulikani"
                else:
                    episode, text = int(m[1]), before
    title = re.sub(r"^[\s\-–]+|[\s\-–]+$", "", " ".join(text.split()))
    if not title:                     # mfano "12A.mp4": tumia jina la folder
        parts = [p for p in folder_path.split("/") if p]
        title = re.sub(r"\b(season|msimu)\s*\d+\b", "", parts[-1], flags=re.I).strip() if parts else ""
    if isinstance(part, str):
        part = int(part) if part.isdigit() else "ABC".index(part.upper()) + 1
    out = {"title": title, "dj": dj, "type": "series" if series else "movie",
           "season": season, "episode": episode, "part": part}
    if series and episode is None:
        reason = reason or "series bila namba ya episode"
    if not title:
        reason = "jina halijatambulika"
    if override:
        out.update({k: v for k, v in override.items() if k in out})
        reason = None
    out["review_reason"] = reason
    return out

def item_id(meta, folder_id, video_id):
    if meta["type"] == "movie" and meta["part"] is None:
        return "swavibe-movie-" + sha(video_id)
    key = f"{folder_id}|{meta['title'].casefold()}|{meta['dj'].casefold()}|{meta['season']}"
    return f"swavibe-{meta['type']}-{sha(key)}"
