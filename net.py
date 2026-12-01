"""Safe HTTP networking helpers with SSRF protection and bounded downloads."""
import ipaddress
import socket
import urllib.parse

_ALLOWED_SCHEMES = {"http", "https"}


def sanitize_http_url(url: str) -> str | None:
    """Pure syntactic URL check (no DNS lookup).

    Rejects whitespace, quotes, control chars, and non-HTTP(S) schemes.
    Returns cleaned URL string or None.
    """
    if not isinstance(url, str):
        return None
    u = url.strip()
    if not u:
        return None
    # Reject control characters, whitespace, quotes, angle brackets
    if any(ord(ch) < 32 or ord(ch) == 127 or ch in ' \t\r\n"\'<>' for ch in u):
        return None
    try:
        parsed = urllib.parse.urlparse(u)
    except Exception:
        return None
    if parsed.scheme.lower() not in _ALLOWED_SCHEMES:
        return None
    if not parsed.netloc or not parsed.hostname:
        return None
    return u


def _is_public_ip(raw_ip: str) -> bool:
    """True only if raw_ip is a globally routable unicast IP."""
    try:
        ip = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return bool(ip.is_global)


def validate_public_url(url: str) -> str | None:
    """Syntactically validate URL and resolve DNS to block non-public IPs."""
    clean = sanitize_http_url(url)
    if not clean:
        return None
    parsed = urllib.parse.urlparse(clean)
    hostname = parsed.hostname
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError:
        return None
    if not infos:
        return None
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            return None
        if not _is_public_ip(sockaddr[0]):
            return None
    return clean


def _request_with_safe_redirects(
    session,
    method: str,
    url: str,
    *,
    headers=None,
    timeout=(5, 15),
    max_redirects: int = 5,
    stream: bool = False,
):
    current = url
    for _ in range(max_redirects + 1):
        safe_url = validate_public_url(current)
        if not safe_url:
            raise ValueError(f"Blocked unsafe or non-public URL: {current[:120]}")
        resp = session.request(
            method,
            safe_url,
            headers=headers,
            timeout=timeout,
            allow_redirects=False,
            stream=stream,
        )
        if resp.is_redirect or resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get("Location")
            resp.close()
            if not loc:
                raise ValueError("Redirect without Location header")
            current = urllib.parse.urljoin(safe_url, loc.strip())
            continue
        return resp
    raise ValueError(f"Too many redirects (>{max_redirects})")


def safe_get(
    session,
    url: str,
    *,
    headers=None,
    timeout=(5, 15),
    max_bytes: int = 5_000_000,
    max_redirects: int = 5,
) -> bytes:
    """Fetch a public HTTP(S) URL safely with redirect SSRF checks and a size cap."""
    resp = _request_with_safe_redirects(
        session,
        "GET",
        url,
        headers=headers,
        timeout=timeout,
        max_redirects=max_redirects,
        stream=True,
    )
    try:
        resp.raise_for_status()
        cl = resp.headers.get("Content-Length")
        if cl and cl.strip().isdigit() and int(cl.strip()) > max_bytes:
            raise ValueError(f"Response Content-Length {cl} exceeds max_bytes={max_bytes}")
        chunks = []
        total = 0
        for chunk in resp.iter_content(chunk_size=8192):
            if not chunk:
                continue
            total += len(chunk)
            if total > max_bytes:
                raise ValueError(f"Response body exceeds max_bytes={max_bytes}")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        resp.close()


def safe_head_image(
    session,
    url: str,
    *,
    headers=None,
    timeout=(5, 10),
    max_redirects: int = 5,
) -> bool:
    """Safely HEAD-check an image URL, validating every redirect hop."""
    try:
        resp = _request_with_safe_redirects(
            session,
            "HEAD",
            url,
            headers=headers,
            timeout=timeout,
            max_redirects=max_redirects,
            stream=False,
        )
        try:
            ct = (resp.headers.get("Content-Type", "") or "").lower()
            return resp.status_code == 200 and ("image" in ct or "octet" in ct or ct == "")
        finally:
            resp.close()
    except Exception:
        return False
