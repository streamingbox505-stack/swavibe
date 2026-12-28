import json, os, pathlib
from .api import Swavibe
from .engine import Engine

def env(name, default=""):
    return os.environ.get(name, "").strip() or default

def main():
    repos = []
    for i in range(1, 9):
        repo, token = env(f"HF_REPO_{i}"), env(f"HF_TOKEN_{i}")
        if bool(repo) != bool(token):
            raise SystemExit(f"HF_REPO_{i} na HF_TOKEN_{i} lazima ziwekwe pamoja")
        if repo:
            repos.append((repo, token))
    if len({r for r, _ in repos}) != len(repos):
        raise SystemExit("HF_REPO imejirudia")
    hub = None
    if repos:
        from .hub import Hub
        hub = Hub(repos)
    path = pathlib.Path("overrides.json")
    cfg = {"mode": env("MODE", "discover"), "confirmed": env("DESTINATION_CONFIRMED").lower() == "yes",
           "workdir": env("WORKDIR", "work"), "outdir": "out", "run_minutes": float(env("RUN_MINUTES", "285")),
           "max_movies": int(env("MAX_MOVIES", "100")), "max_episodes": int(env("MAX_EPISODES", "1000")),
           "repo_limit": float(env("REPO_LIMIT_TB", "6.8")) * 1e12, "max_attempts": int(env("MAX_ATTEMPTS", "5")),
           "batch_files": int(env("BATCH_FILES", "20")), "batch_bytes": float(env("BATCH_GB", "4")) * 1e9,
           "margin_seconds": 900, "only_video": env("TEST_VIDEO_ID"),
           "overrides": json.loads(path.read_text()) if path.exists() else {}}
    shards = int(env("SHARDS", "1"))
    cfg.update(shards=shards, prepare=env("PREPARE") == "yes",
               shard=int(env("SHARD")) if env("SHARD") and shards > 1 else None)
    if cfg["mode"] not in ("discover", "test", "convert"):
        raise SystemExit("MODE: discover, test au convert")
    if cfg["mode"] == "test":
        cfg.update(max_movies=1 , max_episodes=0 if not cfg["only_video"] else 1, batch_files=1)
    api = Swavibe(env("SWAVIBE_BASE", "https://swavibe.com"), env("SWAVIBE_COOKIE"),
                  env("SWAVIBE_AUTHORIZATION"), float(env("REQUEST_DELAY", "0.5")))
    print(json.dumps(Engine(api, hub, cfg).run()["status_counts"]))

main()
