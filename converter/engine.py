import gzip, http.client, json, socket, time
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path
import random
from . import groups, manifest, media, naming
from .api import AuthRequired
from .util import Blocked, now, safe_part, scrub, sha

STATE = "state/state.json.gz"
MANIFEST = "manifest/serving.json"
EXPORT = "manifest/export.json"
WAITING = ("unprepared", "queued", "processing", "preparing", "pending")
TRANSIENT = (401, 403, 408, 425, 429, 500, 502, 503, 504)

def transient(e):
    """Kosa la muda: link/ticket imeisha, CDN imesumbua, au mtandao umekatika."""
    if isinstance(e, Blocked) or isinstance(e, AuthRequired):
        return False
    if isinstance(e, urllib.error.HTTPError):
        return e.code in TRANSIENT
    if isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError, socket.timeout,
                      http.client.HTTPException)):
        return True
    return "download haijakamilika" in str(e) or "link si video" in str(e)

def describe(e):
    if isinstance(e, urllib.error.HTTPError):
        try:
            body = e.read(200).decode("utf-8", "replace").strip()
        except Exception:
            body = ""
        return f"HTTP Error {e.code}: {e.reason}" + (f" ({body})" if body else "")
    return str(e)

class Engine:
    def __init__(self, api, hub, cfg, converter=media.convert):
        self.api, self.hub, self.cfg, self.convert = api, hub, cfg, converter
        self.work = Path(cfg["workdir"]); self.work.mkdir(parents=True, exist_ok=True)
        self.out = Path(cfg["outdir"]); self.out.mkdir(parents=True, exist_ok=True)
        self.writable = bool(hub) and cfg["confirmed"]
        self.state, self.pending, self.used, self.existing = {}, [], {}, {}
        self.run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.deadline = time.monotonic() + cfg["run_minutes"] * 60
        self.done = {"movie": 0, "series": 0}
        self.stopped = None
        self.reclassified = 0

    # ---------- state ----------
    def load(self):
        data = None
        if self.hub:
            data = self.hub.read(self.hub.repos[0], STATE)
        if data is None and (self.out / "state.json.gz").exists():
            data = (self.out / "state.json.gz").read_bytes()
        self.state = json.loads(gzip.decompress(data)) if data else {"folders": {}, "videos": {}}

    def packed_state(self):
        data = gzip.compress(json.dumps(self.state, ensure_ascii=False).encode())
        (self.out / "state.json.gz").write_bytes(data)
        return data

    # ---------- repos ----------
    def scan_repos(self):
        for repo in self.hub.repos:
            files = self.hub.files(repo)
            self.used[repo] = sum(files.values())
            for path, size in files.items():
                if path.startswith("videos/swavibe/") and size:
                    self.existing[path] = (repo, size)

    def pick_repo(self, size):
        k = (self.cfg.get("shard") or 0) % len(self.hub.repos)
        for repo in self.hub.repos[k:] + self.hub.repos[:k]:    # kila shard ina repo yake kwanza
            if self.used[repo] + size <= self.cfg["repo_limit"]:
                return repo
        raise RuntimeError("repo zote zimefika kikomo")

    # ---------- marekebisho ----------
    def parse(self, vid, v):
        if not hasattr(self, "grouped"):
            self.grouped = groups.find([(i, x["name"], x.get("folder_path", ""))
                                        for i, x in self.state["videos"].items()])
        override = self.cfg.get("overrides", {}).get(vid)
        if not override and vid in self.grouped:
            return dict(self.grouped[vid])
        return naming.parse(v["name"], v.get("folder_path", ""), override)

    # ---------- shards ----------
    def state_path(self):
        return f"state/shard-{self.cfg['shard']}.json.gz" if self.cfg.get("shard") is not None else STATE

    def mine(self, vid):
        shard = self.cfg.get("shard")
        return shard is None or int(sha(vid), 16) % self.cfg["shards"] == shard

    def overlay(self, numbers):
        """Chukua matokeo ya shards na kuyaweka juu ya state kuu."""
        for n in numbers:
            data = self.hub.read(self.hub.repos[0], f"state/shard-{n}.json.gz")
            if data:
                for vid, v in json.loads(gzip.decompress(data))["videos"].items():
                    if vid in self.state["videos"] and self.state["videos"][vid]["status"] != "ready":
                        self.state["videos"][vid] = v

    def packed_shard(self):
        if self.cfg.get("shard") is None:
            return self.packed_state()
        return gzip.compress(json.dumps({"videos": {k: v for k, v in self.state["videos"].items()
                                                    if self.mine(k)}}, ensure_ascii=False).encode())

    def reclassify(self):
        """Rekebisha video 'ready' kwenye manifest (movie→series, jina, episode) bila ku-convert tena."""
        moves, additions, to_series = {}, {}, 0
        for vid, v in self.state["videos"].items():
            if v["status"] != "ready":
                continue
            meta = self.parse(vid, v)
            old_meta = v.get("meta") or {}
            if meta["review_reason"] or meta == old_meta:
                continue
            old = v.get("item_id")
            to_series += old_meta.get("type") == "movie" and meta["type"] == "series"
            v.update(meta=meta, item_id=naming.item_id(meta, v["folder_id"], vid))
            iid, item = self.entry(vid, v, v["repo_id"], v["hf_path"])
            moves[sha("swavibe:" + vid)] = old
            additions.setdefault(iid, {**item, "episodes": []})["episodes"] += item["episodes"]
        if additions:
            self.publish(additions, moves)
        self.reclassified = to_series

    # ---------- uteuzi ----------
    def queue(self):
        t = now()
        picked = []
        for vid, v in sorted(self.state["videos"].items(), key=lambda kv: (kv[1].get("path", ""), kv[0])):
            if self.cfg.get("only_video") and vid != self.cfg["only_video"]:
                continue
            if v["status"] == "ready" or v["status"] == "blocked":
                continue
            if v["status"] == "failed" and (v["attempts"] >= self.cfg["max_attempts"] or (v.get("next_attempt_at") or "") > t):
                continue
            if not self.mine(vid):
                continue
            meta = self.parse(vid, v)
            if meta["review_reason"]:
                v.update(status="needs_review", error=meta["review_reason"], meta=meta)
                continue
            v["meta"] = meta
            picked.append(vid)
        return picked

    def entry(self, vid, v, repo, path):
        m = v["meta"]
        iid = v.setdefault("item_id", naming.item_id(m, v["folder_id"], vid))
        return iid, {"title": m["title"], "dj": m["dj"], "source": "SWAVIBE", "type": m["type"], "episodes": [{
            "media_id": sha("swavibe:" + vid), "season": m["season"], "episode": m["episode"], "episode_end": m.get("episode_end"),
            "part": m["part"], "final": m.get("final", False),
            "path": path, "repo": repo, "source_video_id": vid, "raw_name": v["name"],
            "folder_path": v.get("folder_path", "")}]}

    def path_for(self, vid, v):
        return f"videos/swavibe/{safe_part(v['folder_id'])}/{sha('swavibe:' + vid)}.mp4"

    # ---------- uchakataji ----------
    def process(self, vid):
        v = self.state["videos"][vid]
        path = self.path_for(vid, v)
        if path in self.existing:                   # ilishapakiwa; usirudie conversion
            repo, size = self.existing[path]
            self.pending.append((vid, repo, path, None, size))
            return
        v["status"] = "converting"
        out = self.download(vid)
        if out is None:                             # chanzo bado hakiko tayari
            return
        size = out.stat().st_size
        try:
            repo = self.pick_repo(size)
        except RuntimeError:
            out.unlink()
            self.stopped = "repo zote zimefika kikomo"
            raise
        self.used[repo] += size
        v["status"] = "uploading"
        self.pending.append((vid, repo, path, out, size))

    def download(self, vid):
        """Pakua kwa link mpya ya playback kila jaribio (ticket za CDN huisha muda)."""
        v = self.state["videos"][vid]
        attempts = int(self.cfg.get("download_attempts", 4))
        for attempt in range(attempts):
            play = self.api.playback(vid)
            state = str(play.get("state") or "").lower()
            url = play.get("downloadUrl") or play.get("streamUrl")
            if state in WAITING or not url:
                v.update(status="waiting_source", error=f"state={state or 'haipo'}; hakuna link ya media")
                return None
            if url.startswith("/"):
                url = self.api.base + url
            v["source_url"] = url.split("?")[0]
            remaining = self.deadline - time.monotonic()
            try:
                return self.convert(self.api, url, self.work, sha(vid), max(60, remaining))
            except Exception as e:
                if not transient(e) or attempt == attempts - 1:
                    if isinstance(e, (Blocked, AuthRequired)):
                        raise
                    raise RuntimeError(describe(e)) from e
                time.sleep(min(5 * 2 ** attempt, 60))
        raise RuntimeError("download imeshindwa")

    def flush(self):
        if not self.pending:
            return
        batch, self.pending = self.pending, []
        try:
            by_repo = {}
            for vid, repo, path, out, size in batch:
                by_repo.setdefault(repo, []).append((path, out, size))
            for repo, files in by_repo.items():
                new = {p: out for p, out, _ in files if out}
                if new:
                    self.hub.commit(repo, new, f"swavibe: video {len(new)} ({self.run_id})")
                sizes = self.hub.sizes(repo, [p for p, _, _ in files])
                for p, _, size in files:
                    if sizes.get(p) != size:
                        raise RuntimeError(f"uhakiki wa upload umeshindwa: {p}")
            additions = {}
            for vid, repo, path, out, size in batch:
                v = self.state["videos"][vid]
                iid, item = self.entry(vid, v, repo, path)
                additions.setdefault(iid, {**item, "episodes": []})["episodes"] += item["episodes"]
                v.update(status="ready", repo_id=repo, hf_path=path, bytes=size, error=None, ready_at=now())
            self.publish(additions)
            for vid, *_ in batch:
                self.done[self.state["videos"][vid]["meta"]["type"]] += 1
        except Exception as e:
            for vid, *_ in batch:
                self.fail(vid, "upload: " + str(e))
            self.stopped = "upload imeshindwa: " + scrub(e)
        finally:
            for _, _, _, out, _ in batch:
                if out:
                    out.unlink(missing_ok=True)     # tayari imethibitishwa au itarudiwa

    def publish(self, additions, moves=None):
        main = self.hub.repos[0]
        for attempt in range(30):
            head = self.hub.head(main)
            doc = manifest.merge(self.hub.read(main, MANIFEST, head), additions, moves)
            try:
                self.hub.commit(main, {MANIFEST: manifest.dump(doc),
                                       EXPORT: manifest.dump(manifest.export(doc, main)),
                                       self.state_path(): self.packed_shard()},
                                f"swavibe: manifest ({self.run_id})", parent=head)
                break
            except Exception:
                if attempt == 29:
                    raise
                time.sleep(random.uniform(2, 20))     # shard nyingine iliandika kwanza
        back = json.loads(self.hub.read(main, MANIFEST))
        for iid, item in additions.items():
            have = {e["media_id"] for e in back["items"].get(iid, {}).get("episodes", [])}
            if not {e["media_id"] for e in item["episodes"]} <= have:
                raise RuntimeError("manifest read-back imeshindwa")

    def fail(self, vid, message, status="failed"):
        v = self.state["videos"][vid]
        v["attempts"] += 1
        wait = timedelta(minutes=min(30 * 2 ** v["attempts"], 1440))
        v.update(status=status, error=scrub(message), failed_at=now(),
                 next_attempt_at=(datetime.now(timezone.utc) + wait).isoformat(timespec="seconds"))

    def convert_all(self):
        self.scan_repos()
        if self.cfg.get("shard") is None:
            self.reclassify()
        cap = {"movie": self.cfg["max_movies"], "series": self.cfg["max_episodes"]}
        auth_errors, failures, since = 0, 0, None
        for vid in self.queue():
            if self.stopped or time.monotonic() > self.deadline - self.cfg["margin_seconds"]:
                break
            if self.cfg["mode"] == "test" and (failures >= 3 or sum(self.done.values())):
                break
            kind = self.state["videos"][vid]["meta"]["type"]
            waiting = sum(self.state["videos"][p[0]]["meta"]["type"] == kind for p in self.pending)
            if self.done[kind] + waiting >= cap[kind]:          # kikomo ni waliofanikiwa
                continue
            try:
                self.process(vid)
                auth_errors = 0
            except AuthRequired as e:
                self.state["videos"][vid].update(status="auth_required", error=str(e))
                auth_errors += 1
                if "401" in str(e) or auth_errors >= 3:
                    self.stopped = str(e)
            except Blocked as e:
                self.fail(vid, str(e), "blocked")
            except Exception as e:                  # kosa moja halizuii nyingine
                self.fail(vid, str(e))
                failures += 1
            if self.pending:
                since = since or time.monotonic()
                if (len(self.pending) >= self.cfg["batch_files"]
                        or sum(p[4] for p in self.pending if p[3]) >= self.cfg["batch_bytes"]
                        or time.monotonic() - since > 1800):
                    self.flush(); since = None
        self.flush()

    # ---------- ripoti ----------
    def report(self):
        videos, scan = self.state.get("videos", {}), self.state.get("scan", {})
        counts, errors = {}, {"movies": [], "series": [], "needs_review": []}
        for vid, v in videos.items():
            counts[v["status"]] = counts.get(v["status"], 0) + 1
            if v["status"] in ("failed", "blocked", "auth_required", "waiting_source", "needs_review"):
                m = v.get("meta") or {}
                row = {"video_id": vid, "name": v["name"], "folder_path": v.get("folder_path"),
                       "title": m.get("title"), "dj": m.get("dj"), "season": m.get("season"),
                       "episode": m.get("episode"), "part": m.get("part"), "status": v["status"],
                       "error": v.get("error"), "attempts": v["attempts"], "next_attempt_at": v.get("next_attempt_at")}
                key = "needs_review" if v["status"] == "needs_review" else "series" if m.get("type") == "series" else "movies"
                errors[key].append(row)
        indexing = self.state.get("indexing", {})
        summary = {"run_id": self.run_id, "mode": self.cfg["mode"], "finished_at": now(),
                   "wrote_to_hf": self.writable, "scan_complete": bool(scan.get("finished_at")),
                   "scan_folder_errors": scan.get("errors"), "new_videos": scan.get("new_videos"),
                   "folders": len(self.state.get("folders", {})), "videos": len(videos), "status_counts": counts,
                   "ready_this_run": self.done, "movie_to_series": self.reclassified, "repo_bytes": self.used, "indexing": indexing,
                   "warning": ("Orodha ya Swavibe inaweza kuwa ya zamani/isiyokamilika"
                               if indexing.get("state") == "failed" else None),
                   "stopped": self.stopped or scan.get("auth_error")}
        errors = {"run_id": self.run_id, "created_at": now(), "stopped": summary["stopped"], **errors}
        (self.out / "report.json").write_bytes(manifest.dump(summary))
        (self.out / "errors.json").write_bytes(manifest.dump(errors))
        return summary, errors

    def run(self):
        from .discovery import discover
        self.load()
        mode = self.cfg["mode"]
        if mode != "discover" and not self.writable:
            raise SystemExit("Weka HF_REPO_1, HF_TOKEN_1 na DESTINATION_CONFIRMED=yes kwanza")
        shard, prepare = self.cfg.get("shard"), self.cfg.get("prepare")
        if self.hub and self.cfg.get("shards", 1) > 1:
            self.overlay(range(self.cfg["shards"]) if shard is None else [shard])
        limit = self.deadline if mode == "discover" or prepare else time.monotonic() + self.cfg["run_minutes"] * 24
        last = [time.monotonic(), time.monotonic()]
        def checkpoint():
            if time.monotonic() - last[0] > 120:
                data = self.packed_state(); last[0] = time.monotonic()
                if self.writable and last[0] - last[1] > 600:
                    self.hub.commit(self.hub.repos[0], {STATE: data}, "swavibe: checkpoint")
                    last[1] = last[0]
        scan = {}
        if shard is None:
            scan = discover(self.api, self.state, limit, checkpoint)
            self.packed_state()
        try:
            if prepare and self.writable:
                self.scan_repos()
                self.reclassify()
            elif mode != "discover" and not scan.get("auth_error"):
                self.convert_all()
        finally:
            summary, errors = self.report()
            if self.writable:
                tag = "" if shard is None else f"-{shard}"
                self.hub.commit(self.hub.repos[0], {
                    self.state_path(): self.packed_shard(),
                    f"reports/latest{tag}.json": manifest.dump(summary),
                    f"reports/errors-latest{tag}.json": manifest.dump(errors),
                    f"reports/errors/{self.run_id}{tag}.json": manifest.dump(errors)}, f"swavibe: ripoti {self.run_id}")
        if mode == "test" and sum(self.done.values()) != 1:
            raise SystemExit("Jaribio la video moja HALIJAPITA; angalia errors.json")
        return summary
