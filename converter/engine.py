import gzip, json, time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from . import manifest, media, naming
from .api import AuthRequired
from .util import Blocked, now, safe_part, scrub, sha

STATE = "state/state.json.gz"
MANIFEST = "manifest/serving.json"
EXPORT = "manifest/export.json"
WAITING = ("unprepared", "queued", "processing", "preparing", "pending")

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
        for repo in self.hub.repos:                 # jaza ya kwanza, kisha inayofuata
            if self.used[repo] + size <= self.cfg["repo_limit"]:
                return repo
        raise RuntimeError("repo zote zimefika kikomo")

    # ---------- uteuzi ----------
    def queue(self):
        overrides, t = self.cfg.get("overrides", {}), now()
        picked = []
        for vid, v in sorted(self.state["videos"].items(), key=lambda kv: (kv[1].get("path", ""), kv[0])):
            if self.cfg.get("only_video") and vid != self.cfg["only_video"]:
                continue
            if v["status"] == "ready" or v["status"] == "blocked":
                continue
            if v["status"] == "failed" and (v["attempts"] >= self.cfg["max_attempts"] or (v.get("next_attempt_at") or "") > t):
                continue
            meta = naming.parse(v["name"], v.get("folder_path", ""), overrides.get(vid))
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
            "media_id": sha("swavibe:" + vid), "season": m["season"], "episode": m["episode"], "part": m["part"],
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
        play = self.api.playback(vid)
        state = str(play.get("state") or "").lower()
        url = play.get("downloadUrl") or play.get("streamUrl")
        if state in WAITING or not url:
            v.update(status="waiting_source", error=f"state={state or 'haipo'}; hakuna link ya media")
            return
        if url.startswith("/"):
            url = self.api.base + url
        v["source_url"] = url.split("?")[0]
        remaining = self.deadline - time.monotonic()
        out = self.convert(self.api, url, self.work, sha(vid), max(60, remaining))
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

    def publish(self, additions):
        main = self.hub.repos[0]
        for attempt in range(3):
            head = self.hub.head(main)
            doc = manifest.merge(self.hub.read(main, MANIFEST, head), additions)
            try:
                self.hub.commit(main, {MANIFEST: manifest.dump(doc),
                                       EXPORT: manifest.dump(manifest.export(doc, main)),
                                       STATE: self.packed_state()},
                                f"swavibe: manifest ({self.run_id})", parent=head)
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(5)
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
                   "ready_this_run": self.done, "repo_bytes": self.used, "indexing": indexing,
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
        limit = self.deadline if mode == "discover" else time.monotonic() + self.cfg["run_minutes"] * 24
        last = [time.monotonic(), time.monotonic()]
        def checkpoint():
            if time.monotonic() - last[0] > 120:
                data = self.packed_state(); last[0] = time.monotonic()
                if self.writable and last[0] - last[1] > 600:
                    self.hub.commit(self.hub.repos[0], {STATE: data}, "swavibe: checkpoint")
                    last[1] = last[0]
        scan = discover(self.api, self.state, limit, checkpoint)
        self.packed_state()
        try:
            if mode != "discover" and not scan.get("auth_error"):
                self.convert_all()
        finally:
            summary, errors = self.report()
            if self.writable:
                self.hub.commit(self.hub.repos[0], {
                    STATE: self.packed_state(),
                    "reports/latest.json": manifest.dump(summary),
                    "reports/errors-latest.json": manifest.dump(errors),
                    f"reports/errors/{self.run_id}.json": manifest.dump(errors)}, f"swavibe: ripoti {self.run_id}")
        if mode == "test" and sum(self.done.values()) != 1:
            raise SystemExit("Jaribio la video moja HALIJAPITA; angalia errors.json")
        return summary
