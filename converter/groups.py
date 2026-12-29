"""Series zisizo na alama: faili za folder moja zenye jina moja na namba tofauti."""
import collections
from . import naming

def find(videos):
    """videos = [(id, name, folder_path)] -> {id: meta ya series}"""
    groups = collections.defaultdict(list)
    for vid, name, folder in videos:
        x = naming.parse(name, folder, force_series=True)
        if x["type"] == "series" and x["episode"] is not None and not x["review_reason"]:
            groups[(folder, x["title"].casefold(), x["season"])].append((vid, x))
    # namba 3+ tofauti; sequel mbili (mf. 1 na 2) hazihesabiwi
    return {vid: x for rows in groups.values() if len({x["episode"] for _, x in rows}) >= 3 for vid, x in rows}
