"""HTTP fetch helpers with SSRF protection.

Used for fetching user-supplied URLs (recipe import). Blocks non-HTTP
schemes, private/loopback/link-local address ranges, validates every
redirect hop, and caps response size.

DNS rebinding: each hop resolves the host exactly once, every resolved
address must be public, and the TCP connection is then made to those vetted
addresses only. urllib3 never resolves the name itself, so a second lookup
can't swap in an internal address. The original hostname is kept for the
Host header, TLS SNI and certificate verification.
"""
import ipaddress
import socket
import sys
from urllib.parse import urlparse, urljoin

import requests
from requests.adapters import HTTPAdapter
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.util import connection as urllib3_connection
from urllib3.exceptions import ConnectTimeoutError, NewConnectionError

MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # 5 MB
DEFAULT_TIMEOUT = 15
MAX_REDIRECTS = 5


class FetchError(ValueError):
    """Raised when a URL is unsafe or a fetch fails."""


def _is_public_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    # is_global also rules out ranges none of the flags below cover, such as 100.64.0.0/10
    # (carrier-grade NAT, which Tailscale uses for its own network).
    return ip.is_global and not (
        ip.is_private or ip.is_loopback or ip.is_link_local
        or ip.is_multicast or ip.is_reserved or ip.is_unspecified
    )


def _norm_host(host: str) -> str:
    """Lower-case, strip IPv6 brackets and a trailing dot, for comparisons."""
    host = (host or "").strip().lower()
    if host.startswith("[") and host.endswith("]"):
        host = host[1:-1]
    return host.rstrip(".")


def _resolve_vetted(url: str) -> tuple[str, list[str]]:
    """Resolve url's host once; return (hostname, public IPs in resolver order).

    Raises FetchError unless url is http(s) and every address is public.
    """
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise FetchError("Only http and https URLs are allowed.")
    host = parsed.hostname  # already lower-cased and without IPv6 brackets
    if not host:
        raise FetchError("Invalid URL.")
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError:
        raise FetchError("Invalid URL.")
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        raise FetchError("Could not resolve host.")
    if not infos:
        raise FetchError("Could not resolve host.")
    ips: list[str] = []
    for info in infos:
        ip = info[4][0]
        if not _is_public_ip(ip):
            raise FetchError("URL resolves to a private or internal address.")
        if ip not in ips:
            ips.append(ip)
    return host, ips


def validate_public_url(url: str) -> list[str]:
    """Raise FetchError unless url is http(s) and resolves only to public IPs.

    Returns the vetted addresses (callers may ignore them).
    """
    return _resolve_vetted(url)[1]


def _pinned_pool_classes(host: str, ips: list[str]):
    """Connection-pool classes whose connections only dial the vetted IPs."""
    expected = _norm_host(host)

    class _PinnedMixin:
        def _new_conn(self):
            # Only ever connect for the host that was vetted.
            if _norm_host(self.host) != expected:
                raise NewConnectionError(self, "Connection host does not match the vetted host.")
            # Dial the literal IPs. self.host / _dns_host are left alone: urllib3
            # derives the Host header, SNI and certificate hostname from them.
            last_err = None
            for ip in ips:
                try:
                    sock = urllib3_connection.create_connection(
                        (ip, self.port), self.timeout,
                        source_address=self.source_address,
                        socket_options=self.socket_options,
                    )
                except socket.timeout as e:
                    last_err = ConnectTimeoutError(
                        self, f"Connection to {self.host} timed out. (connect timeout={self.timeout})")
                    last_err.__cause__ = e
                except OSError as e:
                    last_err = NewConnectionError(self, f"Failed to establish a new connection: {e}")
                    last_err.__cause__ = e
                else:
                    sys.audit("http.client.connect", self, self.host, self.port)
                    return sock
            raise last_err

    class PinnedHTTPConnection(_PinnedMixin, HTTPConnection):
        pass

    class PinnedHTTPSConnection(_PinnedMixin, HTTPSConnection):
        pass

    class PinnedHTTPConnectionPool(HTTPConnectionPool):
        ConnectionCls = PinnedHTTPConnection

    class PinnedHTTPSConnectionPool(HTTPSConnectionPool):
        ConnectionCls = PinnedHTTPSConnection

    return {"http": PinnedHTTPConnectionPool, "https": PinnedHTTPSConnectionPool}


class _PinnedAdapter(HTTPAdapter):
    """requests adapter that connects to pre-vetted IPs for a single host."""

    def __init__(self, host: str, ips: list[str], **kwargs):
        self._pool_classes = _pinned_pool_classes(host, ips)
        super().__init__(**kwargs)

    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = dict(self._pool_classes)

    def proxy_manager_for(self, proxy, **proxy_kwargs):
        # A proxy would do its own DNS lookup and defeat the pinning.
        raise FetchError("Proxies are not allowed for guarded fetches.")


def _pinned_session(host: str, ips: list[str]) -> requests.Session:
    session = requests.Session()
    session.trust_env = False  # ignore *_PROXY / netrc / CA env overrides
    session.proxies = {}
    adapter = _PinnedAdapter(host, ips)
    session.mount("http://", adapter)
    session.mount("https://", adapter)
    return session


def safe_get(url: str, *, headers: dict | None = None,
             timeout: int = DEFAULT_TIMEOUT,
             max_bytes: int = MAX_RESPONSE_BYTES) -> requests.Response:
    """GET a public URL with SSRF checks on every redirect hop and a size cap.

    Returns a Response whose .content/.text are fully loaded.
    Raises FetchError on any policy violation or non-200 final status.
    """
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        host, ips = _resolve_vetted(current)
        session = _pinned_session(host, ips)
        try:
            resp = session.get(current, headers=headers, timeout=timeout,
                               stream=True, allow_redirects=False)
            try:
                if resp.is_redirect or resp.is_permanent_redirect:
                    location = resp.headers.get("Location")
                    if not location:
                        raise FetchError("Redirect without a Location header.")
                    current = urljoin(current, location)
                    continue
                if resp.status_code != 200:
                    raise FetchError(f"Fetch failed with HTTP {resp.status_code}.")
                content = b""
                for chunk in resp.iter_content(64 * 1024):
                    content += chunk
                    if len(content) > max_bytes:
                        raise FetchError("Response too large.")
                resp._content = content  # make .content/.text available
                return resp
            finally:
                resp.close()
        finally:
            session.close()
    raise FetchError("Too many redirects.")
