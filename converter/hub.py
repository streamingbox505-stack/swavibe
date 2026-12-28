import json, time
from pathlib import Path

class Hub:
    """Kila repo ina token yake. Hakuna operesheni ya kufuta hapa."""
    def __init__(self, repos):                      # [(repo_id, token)]
        from huggingface_hub import HfApi
        self.repos = [r for r, _ in repos]
        self.tokens = dict(repos)
        self.apis = {r: HfApi(token=t) for r, t in repos}

    def retry(self, fn):
        from huggingface_hub.utils import HfHubHTTPError
        for attempt in range(5):
            try:
                return fn()
            except HfHubHTTPError as e:
                status = getattr(e.response, "status_code", None)
                if status not in (429, 500, 502, 503, 504) or attempt == 4:
                    raise
                wait = e.response.headers.get("Retry-After")
                time.sleep(min(float(wait) if wait and wait.isdigit() else 30 * 2 ** attempt, 900))

    def head(self, repo):
        return self.retry(lambda: self.apis[repo].repo_info(repo, repo_type="dataset")).sha

    def files(self, repo):
        def walk():
            tree = self.apis[repo].list_repo_tree(repo, repo_type="dataset", recursive=True)
            return {e.path: e.size for e in tree if getattr(e, "size", None) is not None}
        return self.retry(walk)

    def read(self, repo, path, revision=None):
        """bytes, au None ikiwa faili halipo. Kosa lingine lolote linarushwa."""
        from huggingface_hub import hf_hub_download
        from huggingface_hub.utils import EntryNotFoundError
        try:
            local = self.retry(lambda: hf_hub_download(repo, path, repo_type="dataset", revision=revision,
                                                       token=self.tokens[repo], force_download=True))
        except EntryNotFoundError:
            return None
        return Path(local).read_bytes()

    def commit(self, repo, files, message, parent=None):
        """files = {path_in_repo: bytes au Path}"""
        from huggingface_hub import CommitOperationAdd
        def go():
            ops = [CommitOperationAdd(path_in_repo=p, path_or_fileobj=v if isinstance(v, bytes) else str(v))
                   for p, v in files.items()]
            self.apis[repo].create_commit(repo, ops, commit_message=message, repo_type="dataset",
                                          parent_commit=parent)
        self.retry(go)

    def sizes(self, repo, paths):
        infos = self.retry(lambda: self.apis[repo].get_paths_info(repo, list(paths), repo_type="dataset"))
        return {i.path: i.size for i in infos}
