"""Kutambua jina, DJ, season, episode na part. Ukiwa na shaka: needs_review."""
import json, pathlib, re, unicodedata
from .util import sha

DJS = sorted(json.loads((pathlib.Path(__file__).parent / "djs.json").read_text()), key=len, reverse=True)
EXT = re.compile(r"\.(mp4|m4v|mkv|avi|mpe?g|vob|mov|ts|webm|wmv|flv|3gp|m3u8)$", re.I)
SERIES_DIR = re.compile(r"\b(series|seasons?|tamthilia|miendelezo|mwendelezo)\b", re.I)
# folder yenye range ya episodes: "1-360", "1 205final", "S1-S3"
EP_RANGE = re.compile(r"(?<![\d/-])\b0?1\s*(?:-|to|\s)\s*(?!(?:19|20)\d\d)\d{2,4}(?![\d/])|\bS\d\s*-\s*S\d\b", re.I)
def series_folder(path):
    return bool(SERIES_DIR.search(path)) or any(
        EP_RANGE.search(p) and not re.search(r"movies?\b", p, re.I) for p in path.split("/"))

OTHER_DIR = re.compile(r"new songs|comedy|match highlights|/albam", re.I)
# matangazo na alama zisizo sehemu ya jina
PROMO = re.compile(r"www[. _]\S+?[. ]com\b|=?\s*online\s*=.*$|=?\s*wh?a[st]+t?s?\s?app?.*$|=?\s*\bwhsp\b|👉.*$"
                   r"|=?\s*\buncle\s?d\w*|\bsam\s*(?=www|$)|\+?\b(?:255|0)[67]\d{2}[ -]?\d{3}[ -]?\d{3}\b|~\d+", re.I)
JUNK = re.compile(r"\b(?:xvid|mpeg4|h?evc|10bit|2ch|aac|vvip|hd\d*|dh\d+|sd)\b|\[\s*\.?bz\s*\]"
                  r"|(?<=\d)\s*(?:finn?al[ie]?|fina)\b|\bfinn?al[ie]?\b|\(?\bthe end\b\)?", re.I)
# majina ya DJ/studio yanayoandikwa bila neno "DJ"
ALIASES = [(r"sneck\s?van(?:\s+dee)?|snecky(?:\s?bulldoza)?", "DJ Snecky"), (r"mane\s?voice", "DJ Mane"),
           (r"@?skills(?:\s?dee?jay|\s+d\b)?", "DJ Skills"), (r"babudj|djbabu", "Babu DJ"),
           (r"(?:dj\s?)?cobra(?:\s?dj)?(?=\W*$)", "DJ Cobra"), (r"raja\s?djj", "DJ Rajja"),
           (r"dj\s?(?:murphy|niakhan|smart|bryton|jumakhan)|(?:bryton|jebby|smart)\s?dj", None),
           (r"(?:dj\s?)?mjukuu(?:\s?dj)?", "DJ Mjukuu"), (r"(?<![a-z])(?:dj\s?)?st[ie]vm?tata|djstevmtata", "DJ Mtata"),
           (r"warete\s?dj", "DJ Warete"), (r"dj\s?nia\s?khani?", "DJ Nia Khani"),
           (r"(?<=\d)[\s=]*baba(?:\s?d)?(?=\W*$)", "DJ Baba D"),
           (r"vasco(?:\s?dj)?", "VASCO DJ"),
           (r"pemba boy|swahilmovie|-?\s*samstudio-?|\bleisure\b|=\s*marco\b", "")]

def _take(pattern, text, flags=re.I):
    m = re.search(pattern, text, flags)
    return (m, (text[:m.start()] + " " + text[m.end():])) if m else (None, text)

def _dj(text):
    for pattern, name in ALIASES:
        m, rest = _take(pattern, text)
        if m:
            return rest, (m[0].strip() if name is None else name)
    for known in DJS:
        if known[0].isdigit():
            continue
        m, rest = _take(rf"\(?(?<![a-z]){re.escape(known)}(?![a-z])\)?", text)
        if m:
            return rest, known
    m, rest = _take(r"(?<![a-z])dj\s+[a-z]+", text)
    return (rest, m[0]) if m else (text, "")

def clean(name):
    text = unicodedata.normalize("NFKC", name).strip()
    text = re.sub(r"(?i)(\.(?:avi|mp4|mpg|mkv))\d+(?=\W|$)", r"\1", text)
    text = re.sub(r"(?i)\.avi\s*\d*(?=\.avi$)", "", text)
    text = re.sub(r"(?i)\.+av?$", "", text)        # ".a" / ".av": extension iliyokatika
    while EXT.search(text):
        text = EXT.sub("", text).rstrip(" .")
    text = re.sub(r"(?i)=?\s*\bdidas\b.*$|\btuma neno\b.*$|\boppajohs\b|\+\s*255[\d ]*|\bxvi\b", " ", text)
    text = PROMO.sub(" ", text)
    text = re.sub(r"[._【】]+", " ", text)
    text = PROMO.sub(" ", text)
    text = JUNK.sub(" ", text)
    text = re.sub(r"(?i)(cobra\s*)001\b", r"\1", text)
    text = re.sub(r"(?<!\d)\d{4}[ -]?\d{5,6}(?!\d)|(?<!\d)\d{9,10}(?!\d)", " ", text)   # namba za simu
    text = re.sub(r"(?i)\bepis(?=\s*\d)", "ep ", text)
    text = re.sub(r"\(\d\)(?=\W*$)", " ", text.strip())      # nakala "(2)"
    text = re.sub(r"(?i)(\d)\s*\(\s*([a-c])\s*\)", r"\1\2", text)
    text, dj = _dj(text)
    text = JUNK.sub(" ", text)
    text = re.sub(r"\[\s*\]|\(\s*\)", " ", text)
    return re.sub(r"[-–=\s]+$", "", " ".join(text.split())), dj

def _next(a, b):
    """'45 6' -> 46, '179 80' -> 180, '160=161' -> 161. Vinginevyo None."""
    end = int(b)
    if len(b) < len(a):
        end = int(a[:-len(b)] + b)
        if end <= int(a):
            end += 10 ** len(b)
    return end if 0 < end - int(a) <= 3 else None

def parse(name, folder_path="", override=None, force_series=False):
    final = bool(re.search(r"(?<![a-z])finn?al|(?<=\d)\s*fina", name, re.I))
    text, dj = clean(name)
    text = re.sub(r"(?i)\s+dj$", "", text)
    season = episode = episode_end = part = year = None
    reason = None
    series = force_series or series_folder(folder_path)

    text = re.sub(r"(?<!\d)((?:19|20)\d\d)\s?([A-C])(?![a-z0-9])", lambda x: f"{x[1]} part {x[2]}", text, flags=re.I)
    text = re.sub(r"(?<![A-Za-z])O(?=\d(?!\d))", "0", text)
    m, rest = _take(r"[(\[]?(?<!\d)((?:19|20)\d\d)(?!\d)[)\]]?", text)
    if m and re.search(r"[^\W\d_]", rest):
        year, text = int(m[1]), rest
    m, text = _take(r"(?<![a-z])S(\d{1,2})\s*E(\d{1,4})([A-C])?(?![a-z0-9])", text)
    if m:
        season, episode, part, series = int(m[1]), int(m[2]), m[3], True
    m, text = _take(r"\(?(?<![a-z])(?:season|msimu|sz|s)\s*0?(\d{1,2})(?!\d)\)?", text)
    if not m:
        m, text = _take(r"(?<=[a-z])\((\d)\)|(?<=[a-z]{3})(\d)(?=\s*=)", text)   # NAAGIN(7), country3=
    if m:
        season, series = int(next(g for g in m.groups() if g)), True
    else:
        f = re.search(r"(?<![a-z])(?:season|msimu|s)\s*0?(\d{1,2})(?!\d)", folder_path.split("/")[-1], re.I)
        season = int(f[1]) if f else None
    m, text = _take(r"\bpart\s*(\d{1,2}|[A-C])\b|\bNO\s*0?(\d)([A-C])?\b", text)
    if m:
        part = m[1] or m[2]
    if episode is None:
        m = re.search(r"(?<=[^\W\d_] )E(\d{1,3})(?![a-z0-9]).*$", text, re.I)
        if m:
            episode, series, text = int(m[1]), True, text[:m.start()]
    if episode is None:
        m, text = _take(r"(?:episode|episoe|sehemu(?:\s+ya)?|(?<![a-z])ep)\s*[-#=]*\s*(\d{1,4})(?:\s*([A-C])(?![a-z]))?", text)
        if not m:
            m, text = _take(r"EP(\d{1,4})([A-C])?(?![0-9])|(?<=[a-z])E(\d{2,4})\b|(?<![A-Za-z])E(\d{2,4})\]", text, 0)
        if not m:
            m, text = _take(r"(\d{1,4})\s*bolum\b|\[(\d{1,4})\]", text)
        if m:
            found = [g for g in m.groups() if g]
            episode, series = int(found[0]), True
            part = next((g for g in found[1:] if g.isalpha()), part)
    text = re.sub(r"[-–=\s]+$", "", " ".join(text.split()))
    m = re.search(r"=\s*(\d{2,4})\s+(\d)$", text)
    if episode is None and m and not _next(m[1], m[2]):
        episode, series, text = int(m[1]), True, text[:m.start()]
    if episode is None and series:     # "251 260 w"
        m = re.search(r"(?<!\d)(\d{2,4})(?:\s*[-=&]\s*|\s+)(\d{2,4})(?:\s+[a-z])?$", text, re.I)
        if m and len(m[2]) >= len(m[1]) and 3 < int(m[2]) - int(m[1]) <= 20:
            episode, episode_end, text = int(m[1]), int(m[2]), text[:m.start()]
    if episode is None:     # episodes mbili kwenye faili moja
        m = re.search(r"(?<!\d)(\d{1,4})\s*[A-C]?(\s*[=&-]\s*|\s+)(\d{1,4})\s*[A-C]?$", text, re.I)
        if m and (end := _next(m[1], m[3])) and (series or "=" in m[2]) and (m[2].strip() or len(m[1]) > 1):
            episode, episode_end, series, text = int(m[1]), end, True, text[:m.start()]
        elif m and series and "=" in m[2] and len(m[1]) == 1:     # "Tara 2= 40": msimu 2
            season, episode, text = int(m[1]), int(m[3]), text[:m.start()]
        elif m and series and len(m[1]) > 1:
            reason = "namba nyingi/range; episode haijulikani"
    if episode is None and not reason:
        m = re.search(r"=\s*(\d{1,4})\s*([A-C])?(?![a-z0-9])", text, re.I)
        if m and (series or len(m[1]) > 1):
            episode, part, series, text = int(m[1]), m[2] or part, True, text[:m.start()] + " " + text[m.end():]
    if episode is None and not reason and not part:           # "12B"
        m = re.search(r"(?:^|\s|-|=)(\d{1,4})\s*([A-C])$", text, re.I)
        if m:
            episode, part, series, text = int(m[1]), m[2], True, text[:m.start()]
    if episode is None and series and not reason and not part:
        m = re.search(r"(?<!\d)(\d{1,4})\s*([A-C])?$", text, re.I)
        if m and re.search(r"\d\s*(-|to)\s*$", text[:m.start()]):
            reason = "namba nyingi/range; episode haijulikani"   # "Show 1 - 12"
        elif m:
            episode, part, text = int(m[1]), m[2], text[:m.start()]
        else:
            m = None if year else re.match(r"(\d{1,4})\s*(?=[^\W\d_])", text)   # "591 JHANAK"
            if m:
                episode, text = int(m[1]), text[m.end():]
            else:   # "HONEY WAKE 05 PEMBA BOE", "DOCTOR 148s": namba kisha maneno machache ya DJ
                m = None if year else re.search(r"(?<!\d)(\d{1,4})[st]?(?![\d])[ ,=]*(?:[^\W\d_]+[ =.]*){0,4}$", text)
                if m and re.search(r"[^\W\d_]", text[:m.start()]):
                    episode, text = int(m[1]), text[:m.start()]
    m = re.search(r"(?<=\S)\s+([ab])$", text)
    if m and episode is None and not reason:
        part, text = part or m[1], text[:m.start()]
    title = re.sub(r"\[[^\]]*\]|\{[^}]*\}", " ", text)
    title = re.sub(r"^[\s\-–=.]+|[\s\-–=(\[.]+$", "", " ".join(title.split()))
    if not title:                     # mfano "12A.mp4": tumia jina la folder
        parts = [p for p in folder_path.split("/") if p]
        title = clean(parts[-1])[0] if parts else ""
    if isinstance(part, str):
        part = int(part) if part.isdigit() else "ABC".index(part.upper()) + 1
    if episode is None and not reason and season is not None and re.search(r"(?<![a-z])s0\d\W*$", name, re.I):
        episode = 1                       # "airbender s01" = msimu 1, episode 1
    if series and episode is None and not reason and part and season is None:
        series = False                    # "QAHAR NO1": movie yenye part
    if series and episode is None and not reason:
        if OTHER_DIR.search(folder_path):
            reason = "si filamu/series (wimbo, comedy, michezo)"
        elif year or re.search(r"\bmovie\b", name, re.I):
            series = False            # movie iliyo ndani ya folder ya miendelezo
        else:
            reason = "series bila namba ya episode"
    if re.search(r"bongo\s?movie", name, re.I):        # filamu, si episode ya series
        series, reason = False, None
    if title.casefold() == "polygamist":                # series: vipande vyote; namba hupangwa baadaye
        series, reason = True, None
    if not title:
        reason = "jina halijatambulika"
    out = {"title": title, "dj": dj, "type": "series" if series else "movie",
           "season": season, "episode": episode, "episode_end": episode_end, "part": part,
           "final": final}
    if override:
        out.update({k: v for k, v in override.items() if k in out})
        reason = None
    out["review_reason"] = reason
    return out

def item_id(meta, folder_id, video_id):
    if meta["type"] == "movie" and meta["part"] is None:
        return "swavibe-movie-" + sha(video_id)
    key = f"{folder_id}|{re.sub(r'\W+', '', meta['title'].casefold())}|{meta['dj'].casefold()}|{meta['season']}"
    return f"swavibe-{meta['type']}-{sha(key)}"
