import json, re, shutil, subprocess, urllib.parse
from .util import Blocked, check_url

def probe(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                       capture_output=True, text=True, timeout=300)
    if r.returncode:
        raise RuntimeError("ffprobe imeshindwa: " + r.stderr[-300:])
    d = json.loads(r.stdout)
    video = next((s for s in d["streams"] if s["codec_type"] == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in d["streams"] if s["codec_type"] == "audio"), None)
    return {"video": video, "audio": audio, "duration": float(d["format"].get("duration") or 0)}

def check_playlist(api, url, depth=0, seen=None):
    """Hakiki URL zote za HLS kabla ya kumpa ffmpeg; kataa DRM. Rudisha duration."""
    resp, final = api.open(url)
    with resp:
        text = resp.read(5_000_000).decode("utf-8", "replace")
    if not text.startswith("#EXTM3U"):
        raise RuntimeError("playlist si HLS halali")
    if re.search(r'METHOD=SAMPLE-AES|KEYFORMAT="(?!identity)', text):
        raise Blocked("video ina DRM; haiguswi")
    hosts, children, duration = {}, [], 0.0
    lines = text.splitlines()
    for i, line in enumerate(lines):
        refs = re.findall(r'URI="([^"]+)"', line)
        if line.strip() and not line.startswith("#"):
            refs.append(line.strip())
        if line.startswith("#EXTINF:"):
            duration += float(line[8:].split(",")[0] or 0)
        for ref in refs:
            target = urllib.parse.urljoin(final, ref)
            hosts.setdefault(urllib.parse.urlsplit(target)[:2], target)
            if ".m3u8" in urllib.parse.urlsplit(target).path:
                children.append(target)
    if seen is not None:
        seen.update(urllib.parse.urlsplit(t).hostname for t in [url, final, *hosts.values()])
    for target in hosts.values():
        check_url(target)
    if depth < 2:
        for child in children[:12]:
            duration = max(duration, check_playlist(api, child, depth + 1, seen))
    return duration

def fetch(api, url, dest):
    """Pakua faili, au rudisha ('hls', url, duration)."""
    resp, final = api.open(url, timeout=120)
    with resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        head = resp.read(1024 * 64)
        if head.startswith(b"#EXTM3U") or "mpegurl" in ctype:
            hosts = set()
            duration = check_playlist(api, final, seen=hosts)
            return "hls", final, (duration, hosts)
        if "text/html" in ctype or "json" in ctype:
            raise RuntimeError(f"link si video (Content-Type {ctype}); iframe/embed haikubaliki")
        length = int(resp.headers.get("Content-Length") or 0)
        need = length * 2.2 + 1e9
        if shutil.disk_usage(dest.parent).free < need:
            raise RuntimeError("nafasi ya disk haitoshi kwa faili hili")
        with open(dest, "wb") as out:
            out.write(head)
            shutil.copyfileobj(resp, out, 1024 * 1024)
        if length and dest.stat().st_size != length:
            raise RuntimeError("download haijakamilika")
    return "file", str(dest), (0, set())

def convert(api, url, workdir, stem, timeout):
    raw, out = workdir / f"{stem}.src", workdir / f"{stem}.mp4"
    try:
        kind, source, (expected, hosts) = fetch(api, url, raw)
        inp = []
        if kind == "hls":
            inp += ["-protocol_whitelist", "https,tls,tcp,crypto"]
            headers = api.auth_headers(source)
            if headers and hosts <= {api.host}:     # cookie isiende host nyingine
                inp += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in headers.items())]
        else:
            inp += ["-protocol_whitelist", "file"]
        info_cmd = ["ffprobe", "-v", "error", *inp, "-show_streams", "-show_format", "-of", "json", source]
        r = subprocess.run(info_cmd, capture_output=True, text=True, timeout=min(timeout, 600))
        if r.returncode:
            raise RuntimeError("ffprobe ya chanzo imeshindwa: " + r.stderr[-200:])
        src = json.loads(r.stdout)
        v = next((s for s in src["streams"] if s["codec_type"] == "video"), None)
        a = next((s for s in src["streams"] if s["codec_type"] == "audio"), None)
        if not v:
            raise RuntimeError("chanzo hakina video")
        expected = expected or float(src["format"].get("duration") or 0)
        vopt = ["-c:v", "copy"] if v["codec_name"] == "h264" and v.get("pix_fmt") in ("yuv420p", "yuvj420p") else \
               ["-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-pix_fmt", "yuv420p",
                "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2"]
        aopt = [] if not a else ["-c:a", "copy"] if a["codec_name"] == "aac" else ["-c:a", "aac", "-b:a", "128k"]
        maps = ["-map", "0:V:0", "-map", "0:a:0?"]
        cmd = ["ffmpeg", "-nostdin", "-y", "-v", "error", *inp, "-i", source, *maps, *vopt, *aopt,
               "-movflags", "+faststart", str(out)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if r.returncode:
            raise RuntimeError("ffmpeg imeshindwa: " + r.stderr[-300:])
        result = probe(out)
        if not result["video"] or result["duration"] <= 0 or (a and not result["audio"]):
            raise RuntimeError("MP4 haijapita ukaguzi")
        if expected and result["duration"] < expected * 0.97 - 2:
            raise RuntimeError(f"MP4 imekatika ({result['duration']:.0f}s kati ya {expected:.0f}s)")
        return out
    except subprocess.TimeoutExpired:
        out.unlink(missing_ok=True)
        raise RuntimeError("muda wa conversion umeisha") from None   # command ina credentials
    except Exception:
        out.unlink(missing_ok=True)
        raise
    finally:
        raw.unlink(missing_ok=True)
