import io, json, pathlib, shutil, subprocess, tempfile, unittest
from unittest import mock
from converter import discovery, engine, manifest, media, naming
from converter.api import AuthRequired
from converter.util import Blocked, check_url, safe_part

def vid(i, name): return {"id": i, "name": name, "kind": "video", "size": 10}
def fold(i, name): return {"id": i, "name": name, "kind": "folder"}

class Api:
    base = "https://swavibe.com"
    def __init__(self):
        self.tree = {"root": [[fold("s", "SERIES")], [fold("m", "MOVIES")]],
                     "s": [[vid("a", "ALL AMERICAN 12A BABU DJ.mpg")], [vid("b", "ALL AMERICAN 12B BABU DJ.mpg")]],
                     "m": [[vid("c", "Thai Fighters DJ Mack.mp4")]]}
        self.broken, self.auth = set(), True
    def library(self, folder=None, offset=0):
        f = folder or "root"
        if f in self.broken: raise RuntimeError("HTTP 500")
        pages = self.tree[f]
        return {"rootId": "root", "items": pages[offset], "nextOffset": offset + 1 if offset + 1 < len(pages) else None,
                "breadcrumbs": [], "indexing": {"state": "failed"}}
    def playback(self, v):
        if not self.auth: raise AuthRequired("HTTP 401: ingia")
        return {"state": "ready", "downloadUrl": f"https://cdn.example/{v}"}

class Hub:
    def __init__(self, repos=("u/one", "u/two")):
        self.repos, self.data, self.video_commits = list(repos), {r: {} for r in repos}, 0
        self.fail_upload = False
    def head(self, r): return "h"
    def files(self, r): return {p: len(v) for p, v in self.data[r].items()}
    def read(self, r, p, revision=None): return self.data[r].get(p)
    def commit(self, r, files, message, parent=None):
        if any(p.startswith("videos/") for p in files):
            if self.fail_upload: raise RuntimeError("429 Too Many Requests")
            self.video_commits += 1
        for p, v in files.items(): self.data[r][p] = v if isinstance(v, bytes) else v.read_bytes()
    def sizes(self, r, paths): return {p: len(self.data[r][p]) for p in paths if p in self.data[r]}

def fake_convert(api, url, work, stem, timeout):
    out = work / f"{stem}.mp4"; out.write_bytes(b"x" * 100); return out

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = pathlib.Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, self.tmp)
    def run_engine(self, api, hub, **extra):
        cfg = {"mode": "convert", "confirmed": True, "workdir": self.tmp / "w", "outdir": self.tmp / "o",
               "run_minutes": 60, "max_movies": 100, "max_episodes": 1000, "repo_limit": 1e9, "max_attempts": 5,
               "batch_files": 2, "batch_bytes": 1e9, "margin_seconds": 0, **extra}
        e = engine.Engine(api, hub, cfg, fake_convert); e.run(); return e

class Discovery(Base):
    def test_recursion_pagination_new_and_rename(self):
        api, state = Api(), {}
        discovery.discover(api, state)
        self.assertEqual(set(state["videos"]), {"a", "b", "c"})
        api.tree["s"][0].append(vid("d", "ALL AMERICAN 13 BABU DJ.mpg"))
        api.tree["root"][0] = [fold("s", "SERIES MPYA")]
        scan = discovery.discover(api, state)
        self.assertEqual((scan["new_videos"], scan["new_folders"], len(state["folders"])), (1, 0, 3))
        self.assertEqual(state["folders"]["s"]["name"], "SERIES MPYA")
    def test_repeating_offset_and_failed_scan_keep_history(self):
        api, state = Api(), {}
        discovery.discover(api, state)
        api.library = lambda folder=None, offset=0: {"rootId": "root", "items": [], "nextOffset": 0, "breadcrumbs": []}
        scan = discovery.discover(api, state)
        self.assertEqual(scan["errors"], 1); self.assertEqual(len(state["videos"]), 3)
    def test_resume(self):
        api, state = Api(), {}
        ticks = iter([0, 0, 100])
        with mock.patch("converter.discovery.time.monotonic", lambda: next(ticks, 100)):
            discovery.discover(api, state, deadline=50)
        self.assertIsNone(state["scan"]["finished_at"])
        discovery.discover(api, state)
        self.assertEqual(len(state["videos"]), 3)

class Naming(unittest.TestCase):
    def test_parts(self):
        a = naming.parse("ALL AMERICAN 12A BABU DJ.mpg", "SERIES")
        self.assertEqual((a["title"], a["dj"].lower(), a["episode"], a["part"], a["type"]),
                         ("ALL AMERICAN", "babu dj", 12, 1, "series"))
        self.assertEqual(naming.parse("ALL AMERICAN 12B BABU DJ.mpg")["part"], 2)
    def test_no_invention(self):
        self.assertEqual(naming.parse("Blade Runner 2049.mp4", "MOVIES")["type"], "movie")
        self.assertIsNone(naming.parse("FIGHT AGAINST EVIL 3.mp4", "MOVIES")["episode"])
        self.assertIsNotNone(naming.parse("Show Finale.mp4", "SERIES")["review_reason"])
        self.assertIsNotNone(naming.parse("Show 1 - 12.mp4", "SERIES")["review_reason"])

class Pipeline(Base):
    def test_upload_manifest_merge_second_run(self):
        api, hub = Api(), Hub()
        hub.data["u/one"][engine.MANIFEST] = manifest.dump({"schema": 1, "items": {"old": {"title": "Old", "episodes": [{"media_id": "z", "path": "p"}]}}})
        e = self.run_engine(api, hub)
        items = json.loads(hub.data["u/one"][engine.MANIFEST])["items"]
        self.assertIn("old", items); self.assertEqual(len(items), 3)
        self.assertEqual(e.done, {"movie": 1, "series": 2})
        commits = hub.video_commits
        self.run_engine(api, hub); self.assertEqual(hub.video_commits, commits)
    def test_401_blocks_conversion(self):
        api, hub = Api(), Hub(); api.auth = False
        e = self.run_engine(api, hub)
        self.assertEqual(hub.video_commits, 0); self.assertIn("401", e.stopped)
    def test_upload_failure_not_in_manifest(self):
        hub = Hub(); hub.fail_upload = True
        self.run_engine(Api(), hub)
        self.assertNotIn(engine.MANIFEST, hub.data["u/one"])
        self.assertTrue(json.loads(hub.data["u/one"]["reports/errors-latest.json"])["series"])
    def test_next_repo_when_full_and_limits(self):
        hub = Hub(); e = self.run_engine(Api(), hub, repo_limit=250, max_episodes=1)
        self.assertEqual(e.done, {"movie": 1, "series": 1})
        shutil.rmtree(self.tmp / "o")
        hub = Hub(); self.run_engine(Api(), hub, repo_limit=150, batch_files=1)
        self.assertEqual([sum(p.startswith("videos/") for p in hub.data[r]) for r in hub.repos][1], 1)
    def test_unconfirmed_never_writes(self):
        hub = Hub(); self.run_engine(Api(), hub, mode="discover", confirmed=False)
        self.assertEqual(hub.data, {"u/one": {}, "u/two": {}})
    def test_bad_manifest_not_overwritten(self):
        with self.assertRaises(ValueError): manifest.merge(b'{"items": []}', {})

class Safety(unittest.TestCase):
    def test_private_addresses_and_paths(self):
        private = lambda *a, **k: [(0, 0, 0, "", ("127.0.0.1", 0))]
        for url in ("http://x.com/a", "https://x.com/a"):
            with self.assertRaises(Blocked): check_url(url, private)
        self.assertNotIn("/", safe_part("../../etc"))

@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg haipo")
class RealConversion(Base):
    def test_mpg_to_verified_mp4(self):
        src = self.tmp / "in.mpg"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=d=3:s=320x240", "-f", "lavfi", "-i",
                        "sine=d=3", "-shortest", str(src)], check=True)
        class Resp(io.BytesIO):
            headers = {"Content-Type": "video/mpeg"}
        class A:
            host = "swavibe.com"
            def open(self, url, timeout=0): return Resp(src.read_bytes()), url
        out = media.convert(A(), "https://cdn.example/in", self.tmp, "t", 120)
        info = media.probe(out)
        self.assertEqual((info["video"]["codec_name"], info["audio"]["codec_name"]), ("h264", "aac"))
        data = out.read_bytes(); self.assertLess(data.find(b"moov"), data.find(b"mdat"))


class Reclassify(Base):
    def test_ready_movie_moves_to_series_without_reupload(self):
        api, hub = Api(), Hub()
        api.tree["m"] = [[vid("c", "Saru=548=DJ MSATI.avi")]]
        real = naming.parse
        with mock.patch.object(naming, "parse", lambda n, *a, **k: {**real(n, *a, **k), **({"type": "movie", "episode": None} if n.startswith("Saru") else {})}), mock.patch("converter.groups.find", lambda v: {}):
            self.run_engine(api, hub)
        commits = hub.video_commits
        e = self.run_engine(api, hub)
        items = json.loads(hub.data["u/one"][engine.MANIFEST])["items"]
        self.assertEqual((e.reclassified, hub.video_commits), (1, commits))
        self.assertEqual([i["type"] for i in items.values()], ["series", "series"])

class Shards(Base):
    def test_shards_cover_all_once(self):
        api, hub = Api(), Hub()
        self.run_engine(api, hub, shards=2, prepare=True)
        for n in (0, 1):
            self.run_engine(api, hub, shards=2, shard=n)
        eps = manifest.export(json.loads(hub.data["u/one"][engine.MANIFEST]), "u/one")
        self.assertEqual(len(eps), 3)
        self.assertEqual(len({e["media_id"] for e in eps}), 3)

class Groups(unittest.TestCase):
    def test_siblings_and_dates(self):
        from converter import groups
        from converter.dates import folder_date
        got = groups.find([(str(n), f"SA DUGO 0{n} dj mkalidayo.mp4", "f") for n in (1, 2, 3)]
                          + [("a", "Heat 1.mp4", "f"), ("b", "Heat 2.mp4", "f")])
        self.assertEqual(sorted(got), ["1", "2", "3"])
        self.assertEqual(folder_date("2026A/03/2026/23/03/2026/x"), "2026-03-23")

class NamingPatternTest(unittest.TestCase):
    def test_series_signals(self):
        for name, folder in [("Saru=548=DJ MSATI.avi", "X"), ("Kisasi=206.avi", "X"),
                             ("Kitu 05.mp4", "MIENDELEZO HD"), ("Rang 12.mp4", "Kuch Rang 1 360 dj")]:
            self.assertEqual(naming.parse(name, folder)["type"], "series", name)
        for name, folder in [("John Wick=4.mp4", "X"), ("Heat.mp4", "MOVIES 1-100"), ("Heat.mp4", "J3 1/09/2023")]:
            self.assertEqual(naming.parse(name, folder)["type"], "movie", name)

    def test_user_examples(self):
        for name, want in [("Tumse Pyaar Kitna167. Baba", (167, None, None)),
                           ("BEPANAH PYAAR 251 260 w", (251, 260, None)),
                           ("BEPANAH 187 (a) www.sizoni.com.avi", (187, None, 1))]:
            x = naming.parse(name, "SERIES")
            self.assertEqual((x["episode"], x["episode_end"], x["part"]), want, name)

    def test_user_examples_2(self):
        # (jina, type, season, episode, part, final)
        for name, *want in [
                ("Sherwood E02 \u201dThe Future Robin Hood.av", "series", None, 2, None, False),
                ("The Queens Men 22 OppaJohs +255710", "series", None, 22, None, False),
                ("Hume Tumse Pyaar Kitna167. Baba", "series", None, 167, None, False),
                ('UDARIAN 221=Didas ancleD tuma neno niunge whastp no .mp4",', "series", None, 221, None, False),
                ("Inspiring Generation 18", "series", None, 18, None, False),
                ("Incarnation Of Money 24 Final.dj", "series", None, 24, None, True),
                ("BINTI SIMBA a", "movie", None, None, 1, False),
                ("avatar.the.last.airbender.s01", "series", 1, 1, None, False),
                ("QAHAR NO1..avi", "movie", None, None, 1, False),
                ("BABY NO1..a", "movie", None, None, 1, False),
                ("Blind Waters a xvi", "movie", None, None, 1, False),
                ("Law of Revenge Kisasi=235 2.a", "series", None, 235, None, False),
                ("BOSS'S WIFE 03 VASCO", "series", None, 3, None, False)]:
            x = naming.parse(name, "SERIES")
            self.assertEqual([x[k] for k in ("type", "season", "episode", "part", "final")], want, name)
            self.assertIsNone(x["review_reason"], name)

    def test_polygamist_and_bongo(self):
        x = naming.parse("polygamist S1.mpg", "NAZZARENO")
        self.assertEqual((x["type"], x["season"], x["episode"], x["review_reason"]), ("series", 1, None, None))
        x = naming.parse("ZERISH Bongo Movie Mpya 2025.mp4", "TAMTHILIA YOUTUBE")
        self.assertEqual((x["type"], x["review_reason"]), ("movie", None))

    def test_real_names(self):
        for name, ep in [("Saru=548=DJ MSATI= online=Whatsapp JIUNGE Nasi leo.Avi", 548),
                         ("1005 JHANAK s2.mp4", 1005), ("MERISSA 001. Bolum =DJ REKI..mp4", 1),
                         ("NEERJA 109=king sure (2).mp4", 109), ("Incognito (2025Ep01.mp4", 1),
                         ("SILSILA 01 xvid .avi", 1), ("Hume Tumse Pyaar Kitna72.mp4", 72)]:
            self.assertEqual(naming.parse(name, "SERIES")["episode"], ep, name)
        for name in ["12 Feet Deep 2017 HD Baba Mirinda.www.sizoni.com.mp4"]:
            self.assertIsNone(naming.parse(name, "SERIES")["episode"], name)
        for name, first, last in [("NEERJA 110 1=king sure.mp4", 110, 111), ("Agent Jag=179 80.Mp4", 179, 180),
                                  ("JIN KAMAN = 333 4 King sure.Mp4", 333, 334)]:
            x = naming.parse(name, "SERIES")
            self.assertEqual((x["episode"], x["episode_end"]), (first, last), name)


class DownloadRetry(Base):
    """Link za CDN (ticket) huisha; kila jaribio lazima lichukue link mpya."""
    def run_custom(self, converter, api=None, **extra):
        api = api or Api()
        hub = Hub()
        cfg = {"mode": "convert", "confirmed": True, "workdir": self.tmp / "w", "outdir": self.tmp / "o",
               "run_minutes": 60, "max_movies": 100, "max_episodes": 1000, "repo_limit": 1e9, "max_attempts": 5,
               "batch_files": 2, "batch_bytes": 1e9, "margin_seconds": 0, **extra}
        e = engine.Engine(api, hub, cfg, converter); e.run(); return e, api, hub

    def test_502_and_403_retry_with_fresh_link(self):
        import urllib.error
        calls = []
        class Cdn(Api):
            n = 0
            def playback(self, vid):
                Cdn.n += 1
                return {"state": "ready", "downloadUrl": f"https://cdn.example/{vid}.avi?ticket=t{Cdn.n}"}
        def conv(api, url, work, stem, timeout):
            calls.append(url)
            if len(calls) == 1:
                raise urllib.error.HTTPError(url, 502, "Bad Gateway", {}, io.BytesIO(b"<html>502</html>"))
            if len(calls) == 2:
                raise urllib.error.HTTPError(url, 403, "Forbidden", {}, io.BytesIO(b"Playback link expired"))
            return fake_convert(api, url, work, stem, timeout)
        with mock.patch("converter.engine.time.sleep", lambda s: None):
            e, api, hub = self.run_custom(conv, api=Cdn(), only_video="c")
        self.assertEqual(len(calls), 3)
        self.assertEqual([c.split("ticket=")[1] for c in calls], ["t1", "t2", "t3"])   # ticket mpya kila jaribio
        self.assertEqual(e.done["movie"], 1)

    def test_expired_link_fails_only_after_all_attempts(self):
        import urllib.error
        calls = []
        class Cdn(Api):
            def playback(self, vid):
                return {"state": "ready", "downloadUrl": "https://cdn.example/x.avi?ticket=expired"}
        def conv(api, url, work, stem, timeout):
            calls.append(url)
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, io.BytesIO(b"Playback link expired"))
        with mock.patch("converter.engine.time.sleep", lambda s: None):
            e, api, hub = self.run_custom(conv, api=Cdn(), only_video="c", download_attempts=3)
        self.assertEqual(len(calls), 3)
        v = e.state["videos"]["c"]
        self.assertEqual(v["status"], "failed")
        self.assertIn("403", v["error"])
        self.assertIn("Playback link expired", v["error"])
        self.assertNotIn("ticket=expired", v["error"])
        self.assertNotIn("ticket", v["source_url"])

    def test_drm_is_not_retried(self):
        calls = []
        class Cdn(Api):
            def playback(self, vid):
                return {"state": "ready", "downloadUrl": "https://cdn.example/x.m3u8"}
        def conv(api, url, work, stem, timeout):
            calls.append(url)
            raise Blocked("video ina DRM; haiguswi")
        e, api, hub = self.run_custom(conv, api=Cdn(), only_video="c")
        self.assertEqual((len(calls), e.state["videos"]["c"]["status"]), (1, "blocked"))
