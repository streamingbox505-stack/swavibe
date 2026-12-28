import json, time, urllib.error, urllib.parse, urllib.request
from email.utils import parsedate_to_datetime
from .util import check_url

class AuthRequired(Exception):
    pass

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None

OPENER = urllib.request.build_opener(NoRedirect)

def retry_after(headers, default):
    value = headers.get("Retry-After") if headers else None
    if not value:
        return default
    try:
        return max(0, float(value))
    except ValueError:
        try:
            return max(0, parsedate_to_datetime(value).timestamp() - time.time())
        except (TypeError, ValueError):
            return default

class Swavibe:
    def __init__(self, base="https://swavibe.com", cookie="", authorization="", delay=0.5):
        self.base = base.rstrip("/")
        self.host = urllib.parse.urlsplit(self.base).hostname
        self.cookie, self.authorization, self.delay = cookie, authorization, delay

    def auth_headers(self, url):
        """Credentials zinatumwa kwa host ya Swavibe pekee."""
        h = {}
        if urllib.parse.urlsplit(url).hostname == self.host:
            if self.cookie:
                h["Cookie"] = self.cookie
            if self.authorization:
                h["Authorization"] = self.authorization
        return h

    def open(self, url, timeout=60):
        """GET inayohakiki kila redirect."""
        for _ in range(6):
            check_url(url)
            req = urllib.request.Request(url, headers={"User-Agent": "swavibe-converter/1.0", **self.auth_headers(url)})
            try:
                return OPENER.open(req, timeout=timeout), url
            except urllib.error.HTTPError as e:
                if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
                    url = urllib.parse.urljoin(url, e.headers["Location"])
                    continue
                raise
        raise RuntimeError("redirect nyingi mno")

    def get_json(self, path, params=None):
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        for attempt in range(5):
            time.sleep(self.delay)
            try:
                resp, _ = self.open(url)
                with resp:
                    remaining = resp.headers.get("X-RateLimit-Remaining") or resp.headers.get("RateLimit-Remaining")
                    if remaining is not None and remaining.isdigit() and int(remaining) < 5:
                        time.sleep(retry_after(resp.headers, 20))
                    return json.load(resp)
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    raise AuthRequired(f"HTTP {e.code} kwenye {path}: ingia upya / weka cookie mpya kwenye Secrets")
                if e.code != 429 and e.code < 500 or attempt == 4:
                    raise RuntimeError(f"HTTP {e.code} kwenye {path}")
                time.sleep(min(retry_after(e.headers, 2 ** attempt * 3), 300))
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt == 4:
                    raise RuntimeError(f"mtandao umeshindwa: {e}")
                time.sleep(2 ** attempt * 3)

    def library(self, folder=None, offset=0):
        params = {"offset": offset}
        if folder:
            params["folder"] = folder
        return self.get_json("/api/drive/library", params)

    def playback(self, video_id):
        return self.get_json(f"/api/drive/videos/{urllib.parse.quote(video_id, safe='')}/playback")
