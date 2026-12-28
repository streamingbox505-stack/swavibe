"""Series zisizo na alama: faili za folder moja zenye jina moja na namba tofauti."""
import collections, re
from . import naming

NUM = re.compile(r"^(.*?[^\W\d_].*?)(\s*=\s*|\s*\.\.\s*|\s+)(\d{1,4})\s*([A-C])?\s*=?$", re.I)

def split(name):
    t = naming.EXT.sub("", name)
    t = re.sub(r"\[[^\]]*\]|\{[^}]*\}|\binaendelea\b.*$|\(\d\)\s*$|www\.\S+", " ", t, flags=re.I)
    dj = ""
    for known in (k for k in naming.DJS if not k[0].isdigit()):   # "02 DJ" ingekula episode
        m = re.search(rf"\b{re.escape(known)}\b", t, re.I)
        if m:
            dj, t = known, t[:m.start()] + " " + t[m.end():]
            break
    if not dj:
        m = re.search(r"\bdj\s+[a-z]+\b|\b[a-z]+\s+dj\b", t, re.I)
        if m:
            dj, t = m[0], t[:m.start()] + " " + t[m.end():]
    m = NUM.match(" ".join(t.split()).strip(" -_"))
    if not m:
        return None
    title, sep, ep, part = m[1].strip(" =.-"), m[2], int(m[3]), m[4]
    if 1900 <= ep <= 2099:
        return None
    s = re.search(r"\s+(?:sz|s|season\s*)(\d{1,2})$", title, re.I)
    season = int(s[1]) if s else None
    if s:
        title = title[:s.start()]
    return {"title": title, "dj": dj, "season": season, "episode": ep,
            "part": "ABC".index(part.upper()) + 1 if part else None, "strong": "=" in sep and ep >= 10}

def find(videos):
    """videos = [(id, name, folder_path)] -> {id: meta ya series}"""
    groups = collections.defaultdict(list)
    for vid, name, folder in videos:
        x = split(name)
        if x:
            groups[(folder, x["title"].casefold(), x["season"])].append((vid, x))
    out = {}
    for rows in groups.values():
        # namba 3+ tofauti, au mtindo "JINA=47"; sequel mbili (mf. 1 na 2) hazihesabiwi
        if len({x["episode"] for _, x in rows}) >= 3 or any(x.pop("strong") for _, x in rows):
            for vid, x in rows:
                x.pop("strong", None)
                out[vid] = {**x, "type": "series", "review_reason": None}
    return out
