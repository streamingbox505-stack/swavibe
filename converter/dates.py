import datetime, re

def folder_date(path):
    """Tarehe ya folder kwenye Drive (dd/mm/yyyy), si tarehe rasmi ya release."""
    for d, m, y in reversed(re.findall(r"(?<!\d)(?=(\d{1,2})[/-](\d{1,2})[/-](20\d\d)(?!\d))", path or "")):
        try:
            return datetime.date(int(y), int(m), int(d)).isoformat()
        except ValueError:
            pass
    return None
