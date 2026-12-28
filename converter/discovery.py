import time, uuid
from .api import AuthRequired
from .util import now, scrub

def discover(api, state, deadline=float("inf"), checkpoint=lambda: None):
    """BFS ya folder zote. Queue na offset ni za kudumu; hakuna kinachofutwa."""
    folders, videos = state.setdefault("folders", {}), state.setdefault("videos", {})
    scan = state.get("scan")
    if not scan or scan.get("finished_at"):
        scan = state["scan"] = {"id": "scan-" + uuid.uuid4().hex, "started_at": now(), "queue": [""],
                                "errors": 0, "new_videos": 0, "new_folders": 0, "finished_at": None}
        for f in folders.values():
            f["offset"] = 0
    scan.pop("auth_error", None)
    while scan["queue"] and time.monotonic() < deadline:
        key = scan["queue"][0]
        fid = key or state.get("root_id", "")
        folder = folders.get(fid, {})
        offset, seen = folder.get("offset", 0), set()
        try:
            while True:
                data = api.library(key or None, offset)
                if not key:
                    fid = state["root_id"] = data["rootId"]
                folder = folders.setdefault(fid, {"source_folder_id": fid, "parent_folder_id": None,
                                                  "name": "", "path": "", "first_seen_at": now()})
                state["indexing"] = data.get("indexing") or {}
                crumbs = data.get("breadcrumbs") or []
                if crumbs:
                    folder["breadcrumbs"] = crumbs
                    if crumbs[-1].get("id") == fid:
                        folder["name"] = crumbs[-1].get("name", folder["name"])
                        folder["path"] = "/".join(c.get("name", "") for c in crumbs)
                folder.update(last_seen_at=now(), scan_status="scanning", scan_id=scan["id"], error=None)
                for item in data.get("items") or []:
                    add_item(state, scan, folder, item)
                nxt = data.get("nextOffset")
                if nxt is None:
                    break
                seen.add(offset)
                if nxt in seen or nxt <= offset:
                    raise RuntimeError(f"nextOffset inajirudia ({nxt})")
                offset = folder["offset"] = nxt
                checkpoint()
                if time.monotonic() >= deadline:
                    return scan          # itaendelea hapa run ijayo
            folder.update(offset=0, scan_status="ok", last_successful_scan_at=now())
        except AuthRequired as e:
            scan["auth_error"] = str(e)
            return scan
        except Exception as e:
            scan["errors"] += 1
            folders.setdefault(fid or "root", {"source_folder_id": fid}).update(
                scan_status="failed", error=scrub(e), scan_id=scan["id"])
        scan["queue"].pop(0)
        checkpoint()
    if not scan["queue"]:
        scan["finished_at"] = now()
    return scan

def add_item(state, scan, parent, item):
    iid, kind, t = item.get("id"), item.get("kind"), now()
    if not iid:
        return
    path = item.get("path") or (parent.get("path", "") + "/" + item.get("name", "")).strip("/")
    if kind == "folder":
        f = state["folders"].get(iid)
        if f is None:
            f = state["folders"][iid] = {"source_folder_id": iid, "first_seen_at": t, "offset": 0}
            scan["new_folders"] += 1
        f.update(parent_folder_id=parent["source_folder_id"], name=item.get("name", ""), path=path, last_seen_at=t)
        # kila folder (hata ya zamani) inakaguliwa mara moja kwa scan
        if f.get("queued_in") != scan["id"] and iid != state.get("root_id"):
            f["queued_in"] = scan["id"]
            scan["queue"].append(iid)
    elif kind == "video":
        v = state["videos"].get(iid)
        if v is None:
            v = state["videos"][iid] = {"first_seen_at": t, "status": "discovered", "attempts": 0}
            scan["new_videos"] += 1
        elif v.get("status") != "ready" and (v.get("name"), v.get("size")) != (item.get("name"), item.get("size")):
            v.update(status="discovered", attempts=0, next_attempt_at=None, error=None)
        v.update(name=item.get("name", ""), path=path, folder_id=parent["source_folder_id"],
                 folder_path=parent.get("path", ""), size=item.get("size"), duration=item.get("duration"),
                 preparation=item.get("preparation"), last_seen_at=t)
