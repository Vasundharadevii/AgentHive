"""URL guard shared by browser and web servers: http(s) only, no local/private network targets."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse


def check_url(url: str, allow_local: bool = False) -> str:
    u = urlparse(url.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise ValueError("Only http(s) URLs are allowed.")
    if allow_local:
        return url.strip()
    host = u.hostname
    if host.lower() in ("localhost",) or host.endswith(".local") or host.endswith(".internal"):
        raise ValueError("Local network addresses are blocked.")
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return url.strip()  # unresolved: the browser/HTTP client will report the failure
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            raise ValueError("Private/local network addresses are blocked.")
    return url.strip()
