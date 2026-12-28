import json, urllib.parse

def merge(current, additions):
    """Ongeza tu: item au episode iliyopo haifutwi wala kubadilishwa."""
    doc = json.loads(current) if current else {"schema": 1, "items": {}}
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), dict):
        raise ValueError("manifest iliyopo haina muundo unaotarajiwa; sitaiandika juu yake")
    for iid, item in additions.items():
        target = doc["items"].setdefault(iid, {**item, "episodes": []})
        have = {e.get("media_id") for e in target["episodes"]}
        target["episodes"] += [e for e in item["episodes"] if e["media_id"] not in have]
    return doc

def export(doc, default_repo):
    """Orodha bapa kwa kupeleka data kwingine."""
    rows = []
    for iid, item in doc["items"].items():
        for e in item.get("episodes", []):
            repo = e.get("repo") or default_repo
            rows.append({"item_id": iid, "title": item.get("title"), "dj": item.get("dj"), "type": item.get("type"),
                         "season": e.get("season"), "episode": e.get("episode"), "part": e.get("part"),
                         "media_id": e.get("media_id"), "repo": repo, "path": e.get("path"),
                         "url": f"https://huggingface.co/datasets/{repo}/resolve/main/{urllib.parse.quote(e.get('path') or '')}"})
    rows.sort(key=lambda r: (str(r["type"]), str(r["title"]).casefold(), r["season"] or 0, r["episode"] or 0, r["part"] or 0))
    return rows

def dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=1).encode()
