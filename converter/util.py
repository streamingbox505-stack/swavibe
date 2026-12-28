import hashlib, ipaddress, re, socket, urllib.parse
from datetime import datetime, timezone

def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")

def sha(text, n=16):
    return hashlib.sha1(text.encode()).hexdigest()[:n]

def safe_part(value):
    """Kipande salama cha path (huzuia path traversal na migongano)."""
    clean = re.sub(r"[^A-Za-z0-9_-]", "_", str(value))[:60]
    return clean if clean == str(value) else f"{clean}-{sha(str(value), 8)}"

def scrub(text):
    """Ondoa query strings (signed tokens) kabla ya kuhifadhi au ku-log."""
    return re.sub(r"(https?://[^\s?'\"]+)\?[^\s'\"]*", r"\1?<hidden>", str(text))[:400]

class Blocked(Exception):
    pass

def check_url(url, resolver=socket.getaddrinfo):
    p = urllib.parse.urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password:
        raise Blocked("URL si https salama")
    try:
        infos = resolver(p.hostname, p.port or 443, type=socket.SOCK_STREAM)
    except OSError as e:
        raise RuntimeError(f"DNS imeshindwa: {p.hostname}") from e
    for info in infos:
        if not ipaddress.ip_address(info[4][0].split("%")[0]).is_global:
            raise Blocked("URL inaelekea anwani ya ndani/private")
    return url
