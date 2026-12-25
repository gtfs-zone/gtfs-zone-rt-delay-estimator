"""Downloads from rt-archive, where the recorded feed-days are published."""

import gzip
import urllib.error
import urllib.request

ARCHIVE = "https://rt-archive.gtfs.zone"


def get(url: str) -> bytes | None:
    """The content at `url`, or None if there is none (404). Other errors raise."""
    req = urllib.request.Request(
        url,
        headers={"Accept-Encoding": "gzip", "User-Agent": "gtfs-zone-rt-replay"},
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = resp.read()
            if resp.headers.get("Content-Encoding") == "gzip":
                data = gzip.decompress(data)
            return data
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise
