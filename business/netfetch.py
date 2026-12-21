"""Safe downloads of pictures from the internet (used when reading a customer's image and when Facebook cannot fetch a URL)."""
import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import requests

MAX_BYTES = 8 * 1024 * 1024
UA = {"User-Agent": "Mozilla/5.0 (compatible; CortexBot/1.0)"}


def is_public(url: str) -> bool:
    """http(s) only, and the host must resolve to public addresses (no localhost / LAN / metadata endpoints)."""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return False
    try:
        return all(ipaddress.ip_address(i[4][0]).is_global for i in socket.getaddrinfo(u.hostname, u.port or 443))
    except (OSError, ValueError):
        return False


def download(url: str):
    """(bytes, content_type) of an image: at most 3 redirects (each hop re-checked), image/* only, at most 8 MB."""
    for _ in range(4):
        if not is_public(url):
            raise ValueError("image host is not public")
        r = requests.get(url, headers=UA, timeout=15, stream=True, allow_redirects=False)
        if r.is_redirect:
            url = urljoin(url, r.headers.get("location", ""))
            continue
        r.raise_for_status()
        ctype = (r.headers.get("content-type") or "").split(";")[0].strip().lower()
        if not ctype.startswith("image/"):
            raise ValueError(f"not an image ({ctype or 'unknown type'})")
        data = b""
        for chunk in r.iter_content(65536):
            data += chunk
            if len(data) > MAX_BYTES:
                raise ValueError("image is larger than 8 MB")
        return data, ctype
    raise ValueError("too many redirects")
