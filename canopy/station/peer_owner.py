"""Who owns the other end of a loopback connection.

Loopback is shared by every account on the machine: a process of another
user (a second login, a service account) can connect to ``127.0.0.1`` just
like the owner's browser, and it can send any header it likes. Local open
access (``surface_security.open_access_granted``) is meant for the machine's
own user, so the peer socket's owning process is looked up and its account
compared with the account this process runs under.

The lookup applies only to requests that arrived on a real socket: the place
that binds the listener wraps its app in :func:`from_socket`, which marks each
scope. In-process ASGI callers (the app calling its own routes, tests,
embedders) have no socket to look up and are left alone.

Verdicts:

``same``     the peer runs as this process's user;
``system``   the peer runs as the operating system itself (``SYSTEM`` /
             ``root``) — it already controls the machine, and local traffic
             filters run under it;
``other``    the peer runs as a different account;
``unknown``  the connection could not be found or its owner not read.

Only ``same`` and ``system`` count as the local user. Supported on Windows
(``GetExtendedTcpTable``) and Linux (``/proc/net/tcp``); elsewhere there is no
cheap, dependency-free lookup, so the check stays out of the way there.

The other direction is :func:`listener_verdict`: a program that sends this
person's control key to a loopback port asks first who listens there. That
question is rare enough for macOS to answer it with ``lsof``.

Dependency-light on purpose (stdlib only): the module is imported by the
security boundary on the boot critical path.
"""

from __future__ import annotations

import ipaddress
import os
import sys
import threading
import time
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any, Literal

Verdict = Literal["same", "system", "other", "unknown"]
#: ``(client_host, client_port, server_host, server_port) -> Verdict``
Resolver = Callable[[str, int, str, int], Verdict]

#: The verdicts that count as the local user; ``None`` is "no lookup here".
LOCAL_USER: tuple[Verdict | None, ...] = (None, "same", "system")

#: Scope key set by :func:`from_socket`. Clients cannot forge it: an ASGI
#: scope is built by the server from the wire request, and no header or
#: query value becomes a scope key.
SOCKET_SCOPE_KEY = "dodaios.peer_owner.socket"

_LOCK = threading.Lock()
_RESOLVER: Resolver | None = None
_RESOLVER_LOADED = False

#: Verdicts already reached, keyed by the identity of the connection's
#: ``scope["client"]`` tuple. The server builds that tuple once per connection
#: and hands the same object to every request on it; the cache keeps a
#: reference, so the identity cannot be reused by a later connection while its
#: entry lives. A new connection therefore always gets a fresh lookup, even
#: when it reuses the port of one that just closed.
_CACHE: dict[int, tuple[Any, Verdict, float]] = {}
_CACHE_TTL_S = 30.0
_CACHE_MAX = 512


def from_socket(
    app: Callable[[Any, Any, Any], Awaitable[None]],
) -> Callable[[Any, Any, Any], Awaitable[None]]:
    """Wrap the app a real listener serves, so its peers are looked up.

    Returns a plain async function on purpose: the server's ASGI-version
    probe reads a bound method or callable object as ASGI2.
    """

    async def socket_app(scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") in ("http", "websocket"):
            scope[SOCKET_SCOPE_KEY] = True
        await app(scope, receive, send)

    return socket_app


def set_resolver(resolver: Resolver | None) -> None:
    """Replace the platform lookup (tests). ``None`` restores the default."""
    global _RESOLVER, _RESOLVER_LOADED
    with _LOCK:
        _RESOLVER = resolver
        _RESOLVER_LOADED = resolver is not None
        _CACHE.clear()


def _platform_resolver() -> Resolver | None:
    if sys.platform == "win32":
        return _windows_owner
    if sys.platform.startswith("linux"):
        return _linux_owner
    return None


def _resolver() -> Resolver | None:
    global _RESOLVER, _RESOLVER_LOADED
    with _LOCK:
        if not _RESOLVER_LOADED:
            _RESOLVER = _platform_resolver()
            _RESOLVER_LOADED = True
        return _RESOLVER


def _endpoint(value: Any) -> tuple[str, int] | None:
    if not isinstance(value, (tuple, list)) or len(value) < 2:
        return None
    host, port = value[0], value[1]
    if not isinstance(host, str) or not isinstance(port, int) or not 0 < port <= 65535:
        return None
    return host, port


def peer_verdict(scope: MutableMapping[str, Any]) -> Verdict | None:
    """The owner of ``scope``'s peer, or ``None`` when no lookup applies."""
    if scope.get(SOCKET_SCOPE_KEY) is not True:
        return None
    resolver = _resolver()
    if resolver is None:
        return None
    raw_client = scope.get("client")
    client = _endpoint(raw_client)
    server = _endpoint(scope.get("server"))
    if client is None or server is None:
        return "unknown"

    now = time.monotonic()
    key = id(raw_client)
    with _LOCK:
        hit = _CACHE.get(key)
        if hit is not None and hit[0] is raw_client and hit[2] >= now:
            return hit[1]

    try:
        verdict = resolver(client[0], client[1], server[0], server[1])
        if verdict == "unknown":
            # The table is read without a lock on the stack; one retry covers
            # a connection that was mid-setup in the first snapshot.
            verdict = resolver(client[0], client[1], server[0], server[1])
    except Exception:  # noqa: BLE001 — a failed lookup must deny, never crash a request
        verdict = "unknown"

    with _LOCK:
        if len(_CACHE) >= _CACHE_MAX:
            for stale in [k for k, v in _CACHE.items() if v[2] < now]:
                del _CACHE[stale]
            if len(_CACHE) >= _CACHE_MAX:
                _CACHE.clear()
        _CACHE[key] = (raw_client, verdict, now + _CACHE_TTL_S)
    return verdict


def peer_is_local_user(scope: MutableMapping[str, Any]) -> bool:
    """Whether the peer may count as the machine's own user.

    True when no lookup applies (an in-process request, or a platform without
    a lookup), so callers combine it with their other loopback checks.
    """
    return peer_verdict(scope) in LOCAL_USER


#: "unknown" is mostly "nobody", so a known owner says more.
_WORST_FIRST: tuple[Verdict, ...] = ("other", "system", "same", "unknown")


def listener_verdict(host: str, port: int) -> Verdict | None:
    """The owner of the program that listens on loopback ``host:port``.

    ``unknown`` when nobody does or nobody can tell, ``None`` on a platform
    without a lookup. A control key goes to no other verdict than :data:`LOCAL_USER`.
    """
    if host == "localhost":  # a client may try either
        both = [listener_verdict(address, port) for address in ("127.0.0.1", "::1")]
        return min((v for v in both if v), key=_WORST_FIRST.index, default=None)
    host = host.removeprefix("::ffff:")  # an IPv4 address in IPv6 spelling
    # Who connects to "every address" reaches loopback.
    host = {"0.0.0.0": "127.0.0.1", "::": "::1"}.get(host, host)  # noqa: S104 - read, not bound
    try:
        if sys.platform == "win32":
            return _windows_listener(host, port)
        if sys.platform == "darwin":
            return _macos_listener(host, port)
        if sys.platform.startswith("linux"):
            return _linux_listener(host, port)
    except Exception:  # broad-except: a failed lookup vouches for nobody
        return "unknown"
    return None


def anothers_program(base_url: str) -> bool:
    """Whether a program of another account answers ``base_url`` on this computer.

    The address is looked up like the connection will be, so its spelling does not
    matter (``127.1``, a name of the hosts file, this computer's own LAN address).
    """
    import socket
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(base_url)
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if not parts.hostname:
            return False
        found = socket.getaddrinfo(parts.hostname, port, type=socket.SOCK_STREAM)
    except (OSError, ValueError):  # no address, so nothing will be sent to one either
        return False
    for family, _kind, _proto, _name, address in found:
        try:  # only an address of this computer can be bound
            with socket.socket(family, socket.SOCK_STREAM) as probe:
                probe.bind((address[0], 0, *address[2:]))
        except OSError:  # another machine's program is not looked up here
            continue
        if listener_verdict(str(address[0]).partition("%")[0], port) == "other":
            return True
    return False


def _serving(host: str, found: list[tuple[str, Verdict]]) -> Verdict:
    """The verdict for whoever answers ``host`` among the listeners on its port.

    The kernel prefers a listener on the address itself over one on every address.
    """
    every = ("::",) if ":" in host else ("0.0.0.0", "::")  # noqa: S104 - read, not bound
    for addresses in ((host,), every):
        verdicts = [verdict for address, verdict in found if address in addresses]
        if verdicts:
            return min(verdicts, key=_WORST_FIRST.index)
    return "unknown"


# ---------------------------------------------------------------------------
# Linux — /proc/net/tcp and /proc/net/tcp6 list every socket with its uid.
# ---------------------------------------------------------------------------


def _proc_address(text: str) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, int] | None:
    """``0100007F:1F90`` / 32-hex-digit IPv6 form → (address, port)."""
    raw, _, port_hex = text.partition(":")
    try:
        port = int(port_hex, 16)
        data = bytes.fromhex(raw)
    except ValueError:  # not an address column; the caller skips the line
        return None
    # The kernel prints each 32-bit word in host byte order.
    if sys.byteorder == "little":
        data = b"".join(data[i : i + 4][::-1] for i in range(0, len(data), 4))
    if len(data) == 4:
        return ipaddress.IPv4Address(data), port
    if len(data) == 16:
        address = ipaddress.IPv6Address(data)
        return (address.ipv4_mapped or address), port
    return None


def _same_address(a: ipaddress.IPv4Address | ipaddress.IPv6Address, text: str) -> bool:
    try:
        b: ipaddress.IPv4Address | ipaddress.IPv6Address = ipaddress.ip_address(text)
    except ValueError:  # a host name is never the address being looked for
        return False
    if isinstance(b, ipaddress.IPv6Address) and b.ipv4_mapped is not None:
        b = b.ipv4_mapped
    return a == b


def _uid_from_proc_table(
    table: str, client_host: str, client_port: int, server_host: str, server_port: int
) -> int | None:
    """The uid of the socket whose local end is the client, or ``None``."""
    for line in table.splitlines()[1:]:
        fields = line.split()
        if len(fields) < 8:
            continue
        local = _proc_address(fields[1])
        remote = _proc_address(fields[2])
        if local is None or remote is None:
            continue
        if local[1] != client_port or remote[1] != server_port:
            continue
        if not _same_address(local[0], client_host) or not _same_address(remote[0], server_host):
            continue
        try:
            return int(fields[7])
        except ValueError:  # a malformed uid column counts as "not found"
            return None
    return None


def _linux_owner(client_host: str, client_port: int, server_host: str, server_port: int) -> Verdict:
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(path, encoding="ascii", errors="replace") as fh:
                table = fh.read()
        except OSError:  # no such table here (IPv6 off); the other one decides
            continue
        uid = _uid_from_proc_table(table, client_host, client_port, server_host, server_port)
        if uid is None:
            continue
        return _uid_verdict(uid)
    return "unknown"


def _uid_verdict(uid: int) -> Verdict:
    if uid == os.geteuid():  # type: ignore[attr-defined]  # POSIX only
        return "same"
    return "system" if uid == 0 else "other"


def same_linux_account(client: tuple[str, int], server: tuple[str, int]) -> bool:
    """Whether the Linux TCP tables confirm this account owns the exact client end."""
    return sys.platform.startswith("linux") and _linux_owner(*client, *server) == "same"


_SOCK_DIAG = 4  # the netlink family; linux/sock_diag.h and linux/inet_diag.h name the rest
_SOCK_DIAG_BY_FAMILY = 20
_INET_DIAG_CGROUP_ID = 21


def made_by(client: tuple[str, int], server: tuple[str, int]) -> tuple[int, int | None] | None:
    """The account a connection's client end was made under, and the control group it was made in
    (:func:`control_group`), which Linux also says of a program that hides what it has open.

    ``None`` when this computer holds no such end, and on another system.
    """
    if not sys.platform.startswith("linux"):
        return None
    import socket
    import struct

    here, there = ipaddress.ip_address(client[0]), ipaddress.ip_address(server[0])
    family = socket.AF_INET6 if here.version == 6 else socket.AF_INET
    asked = struct.pack("=BBxxI", family, socket.IPPROTO_TCP, 0xFFFFFFFF)  # in any state
    asked += struct.pack("!HH16s16s", client[1], server[1], here.packed, there.packed)
    asked += struct.pack("=I8s", 0, b"\xff" * 8)  # on any card, without a cookie
    head = struct.pack("=IHHII", 16 + len(asked), _SOCK_DIAG_BY_FAMILY, 1, 0, 0)
    try:
        with socket.socket(socket.AF_NETLINK, socket.SOCK_RAW, _SOCK_DIAG) as kernel:
            kernel.settimeout(1.0)
            kernel.send(head + asked)
            said = kernel.recv(65536)
    except OSError:  # a kernel or a sandbox without this table
        return None
    if struct.unpack_from("=H", said, 4)[0] != _SOCK_DIAG_BY_FAMILY:  # an error: no such end
        return None
    at, group = 88, None  # behind both heads, the attributes
    while at + 4 <= len(said):
        size, kind = struct.unpack_from("=HH", said, at)
        if kind == _INET_DIAG_CGROUP_ID:
            group = int(struct.unpack_from("=Q", said, at + 4)[0])
        at += max(size + 3 & ~3, 4)
    return int(struct.unpack_from("=I", said, 80)[0]), group


def control_group(pid: int) -> int | None:
    """The id of the control group a program runs in; ``None`` when Linux does not say."""
    root = "/sys/fs/cgroup"
    if not os.path.exists(f"{root}/cgroup.controllers"):  # beside the groups of the older kind
        root += "/unified"
    try:
        with open(f"/proc/{pid}/cgroup", encoding="utf-8", errors="surrogateescape") as lines:
            named = next((line for line in lines if line.startswith("0::")), None)
        return None if named is None else os.stat(root + named[3:].rstrip("\n")).st_ino
    except OSError:  # it has ended, or the groups are not to be seen from here
        return None


_PROC_LISTEN = "0A"


def _linux_listener(host: str, port: int) -> Verdict:
    found: list[tuple[str, Verdict]] = []
    for path in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(path, encoding="ascii", errors="replace") as fh:
                rows = [line.split() for line in fh.read().splitlines()[1:]]
        except OSError:  # no such table here (IPv6 off); the other one decides
            continue
        for fields in rows:
            local = _proc_address(fields[1]) if len(fields) > 7 else None
            if local is not None and local[1] == port and fields[3] == _PROC_LISTEN:
                found.append((str(local[0]), _uid_verdict(int(fields[7]))))
    return _serving(host, found)


# ---------------------------------------------------------------------------
# macOS — lsof shows an ordinary account the sockets of its own programs only.
# ---------------------------------------------------------------------------


def _macos_listener(host: str, port: int) -> Verdict:
    import socket

    verdict = _macos_listed(host, port)
    if verdict == "unknown":
        with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET) as probe:
            probe.settimeout(1.0)
            if probe.connect_ex((host, port)) == 0:
                # Somebody answers. This person's own program may have started since the
                # first look; one that lsof still does not show belongs to somebody else.
                verdict = _macos_listed(host, port)
                return "other" if verdict == "unknown" else verdict
    return verdict


def _macos_listed(host: str, port: int) -> Verdict:
    import subprocess

    from dodaios.core.process_utils import NO_WINDOW_CREATIONFLAGS

    listed = subprocess.run(  # noqa: S603 - fixed program, numeric argument
        ["/usr/sbin/lsof", "-nP", f"-iTCP:{int(port)}", "-sTCP:LISTEN", "-Fun"],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=5,
        creationflags=NO_WINDOW_CREATIONFLAGS,
    ).stdout
    found: list[tuple[str, Verdict]] = []
    owner: Verdict = "unknown"
    for line in listed.splitlines():
        if line.startswith("u"):
            owner = _uid_verdict(int(line[1:]))
        elif line.startswith("n"):
            address = line[1:].rpartition(":")[0].strip("[]")
            found.append(("0.0.0.0" if address == "*" else address, owner))  # noqa: S104
    return _serving(host, found)


# ---------------------------------------------------------------------------
# Windows — the TCP table names the owning process; its token names the user.
# ---------------------------------------------------------------------------

_AF_INET = 2
_AF_INET6 = 23
_TCP_TABLE_OWNER_PID_LISTENER = 3
_TCP_TABLE_OWNER_PID_CONNECTIONS = 4
_ERROR_INSUFFICIENT_BUFFER = 122
_ERROR_ACCESS_DENIED = 5
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_USER_CLASS = 1
_WIN_LOCAL_SYSTEM_SID = 22
_SYSTEM_PID = 4

_WIN32_LOCK = threading.Lock()
_WIN32_CACHE: dict[str, Any] | None = None


def _win32_api() -> dict[str, Any]:
    """Lazily load and configure Win32 DLL handles and current-process SID once."""
    global _WIN32_CACHE
    if _WIN32_CACHE is not None:
        return _WIN32_CACHE
    with _WIN32_LOCK:
        if _WIN32_CACHE is not None:
            return _WIN32_CACHE
        import ctypes
        from ctypes import wintypes

        iphlpapi = ctypes.WinDLL("iphlpapi")
        get_table = iphlpapi.GetExtendedTcpTable
        get_table.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(wintypes.DWORD),
            wintypes.BOOL,
            wintypes.ULONG,
            ctypes.c_int,
            wintypes.ULONG,
        ]
        get_table.restype = wintypes.DWORD

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        advapi32.OpenProcessToken.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.HANDLE),
        ]
        advapi32.OpenProcessToken.restype = wintypes.BOOL
        advapi32.GetTokenInformation.argtypes = [
            wintypes.HANDLE,
            ctypes.c_int,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        advapi32.GetTokenInformation.restype = wintypes.BOOL
        advapi32.EqualSid.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        advapi32.EqualSid.restype = wintypes.BOOL
        advapi32.IsWellKnownSid.argtypes = [ctypes.c_void_p, ctypes.c_int]
        advapi32.IsWellKnownSid.restype = wintypes.BOOL

        own_buf: Any | None = None
        own_sid = 0
        token = wintypes.HANDLE()
        if advapi32.OpenProcessToken(
            kernel32.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)
        ):
            try:
                own_buf = _windows_token_user(kernel32, advapi32, token)
                if own_buf is not None:
                    own_sid = int(ctypes.cast(own_buf, ctypes.POINTER(ctypes.c_void_p))[0] or 0)
            finally:
                kernel32.CloseHandle(token)

        _WIN32_CACHE = {
            "get_table": get_table,
            "kernel32": kernel32,
            "advapi32": advapi32,
            "own_buf": own_buf,
            "own_sid": own_sid,
        }
        return _WIN32_CACHE


def _windows_table(family: int, kind: int) -> Any | None:
    """The TCP table of ``family``, or ``None`` when Windows does not give it."""
    import ctypes
    from ctypes import wintypes

    get_table = _win32_api()["get_table"]
    size = wintypes.DWORD(0)
    get_table(None, ctypes.byref(size), False, family, kind, 0)
    for _ in range(4):  # the table can grow between the size call and the read
        buf = ctypes.create_string_buffer(size.value + 4096)
        size = wintypes.DWORD(len(buf))
        rc = get_table(buf, ctypes.byref(size), False, family, kind, 0)
        if rc == 0:
            return buf
        if rc != _ERROR_INSUFFICIENT_BUFFER:
            return None
    return None


def _windows_listeners(table: bytes, family: int, port: int) -> list[tuple[str, int]]:
    """``(address, pid)`` of the listeners on ``port`` in one TCP table."""
    import struct

    # Offsets of the local address, the local port and the pid (see _windows_pid).
    ipv4 = family == _AF_INET
    row, at, size, port_at, pid_at = (24, 4, 4, 8, 20) if ipv4 else (56, 0, 16, 20, 52)
    (count,) = struct.unpack_from("<I", table, 0)
    found = []
    for base in range(4, min(4 + count * row, len(table) - row + 1), row):
        if table[base + port_at : base + port_at + 2] == port.to_bytes(2, "big"):
            address = ipaddress.ip_address(bytes(table[base + at : base + at + size]))
            found.append((str(address), int(struct.unpack_from("<I", table, base + pid_at)[0])))
    return found


def _windows_listener(host: str, port: int) -> Verdict:
    found: list[tuple[str, Verdict]] = []
    for family in (_AF_INET, _AF_INET6):
        table = _windows_table(family, _TCP_TABLE_OWNER_PID_LISTENER)
        if table is not None:
            pids = _windows_listeners(table.raw, family, port)
            found += [(address, _windows_pid_owner(pid)) for address, pid in pids]
    return _serving(host, found)


def _windows_pid(
    client_host: str, client_port: int, server_host: str, server_port: int
) -> int | None:
    """PID of the process whose socket is the client end, or ``None``."""
    import struct

    try:
        client_ip = ipaddress.ip_address(client_host)
        server_ip = ipaddress.ip_address(server_host)
    except ValueError:  # a host name, not an address: nothing to look up
        return None
    if client_ip.version != server_ip.version:
        return None
    family = _AF_INET if client_ip.version == 4 else _AF_INET6
    buf = _windows_table(family, _TCP_TABLE_OWNER_PID_CONNECTIONS)
    if buf is None:
        return None

    (count,) = struct.unpack_from("<I", buf, 0)
    client_port_be = client_port.to_bytes(2, "big")
    server_port_be = server_port.to_bytes(2, "big")
    if family == _AF_INET:
        # MIB_TCPROW_OWNER_PID: state, local addr, local port, remote addr,
        # remote port, pid — six DWORDs; addresses and ports in network order.
        row = 24
        want_local = client_ip.packed
        want_remote = server_ip.packed
        for i in range(count):
            base = 4 + i * row
            if base + row > len(buf):
                break
            if (
                buf[base + 4 : base + 8] == want_local
                and buf[base + 8 : base + 10] == client_port_be
                and buf[base + 12 : base + 16] == want_remote
                and buf[base + 16 : base + 18] == server_port_be
            ):
                return int(struct.unpack_from("<I", buf, base + 20)[0])
        return None
    # MIB_TCP6ROW_OWNER_PID: local addr[16], local scope, local port,
    # remote addr[16], remote scope, remote port, state, pid.
    row = 56
    want_local = client_ip.packed
    want_remote = server_ip.packed
    for i in range(count):
        base = 4 + i * row
        if base + row > len(buf):
            break
        if (
            buf[base : base + 16] == want_local
            and buf[base + 20 : base + 22] == client_port_be
            and buf[base + 24 : base + 40] == want_remote
            and buf[base + 44 : base + 46] == server_port_be
        ):
            return int(struct.unpack_from("<I", buf, base + 52)[0])
    return None


def _windows_token_user(kernel32: Any, advapi32: Any, token: Any) -> Any | None:
    """``TOKEN_USER`` buffer of ``token`` (the SID pointer is its first field)."""
    import ctypes
    from ctypes import wintypes

    needed = wintypes.DWORD(0)
    advapi32.GetTokenInformation(token, _TOKEN_USER_CLASS, None, 0, ctypes.byref(needed))
    if not needed.value:
        return None
    buf = ctypes.create_string_buffer(needed.value)
    if not advapi32.GetTokenInformation(
        token, _TOKEN_USER_CLASS, buf, needed.value, ctypes.byref(needed)
    ):
        return None
    return buf


def _windows_owner(
    client_host: str, client_port: int, server_host: str, server_port: int
) -> Verdict:
    return _windows_pid_owner(_windows_pid(client_host, client_port, server_host, server_port))


def _windows_pid_owner(pid: int | None) -> Verdict:
    import ctypes
    from ctypes import wintypes

    if pid is None or pid == 0:
        return "unknown"
    if pid == _SYSTEM_PID:
        return "system"
    if pid == os.getpid():
        return "same"

    api = _win32_api()
    kernel32 = api["kernel32"]
    advapi32 = api["advapi32"]
    own_sid = api["own_sid"]
    if not own_sid:
        return "unknown"

    def token_user(process: Any) -> Any | None:
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(process, _TOKEN_QUERY, ctypes.byref(token)):
            return None
        try:
            return _windows_token_user(kernel32, advapi32, token)
        finally:
            kernel32.CloseHandle(token)

    def sid_of(buf: Any) -> int:
        return int(ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0] or 0)

    process = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not process:
        # A process of this user can always be opened for a limited query, so
        # a refusal means the peer belongs to someone else.
        return "other" if ctypes.get_last_error() == _ERROR_ACCESS_DENIED else "unknown"
    try:
        peer = token_user(process)
        if peer is None:
            return "other" if ctypes.get_last_error() == _ERROR_ACCESS_DENIED else "unknown"
        peer_sid = sid_of(peer)
        if advapi32.EqualSid(peer_sid, own_sid):
            return "same"
        if advapi32.IsWellKnownSid(peer_sid, _WIN_LOCAL_SYSTEM_SID):
            return "system"
        return "other"
    finally:
        kernel32.CloseHandle(process)


__all__ = [
    "LOCAL_USER",
    "SOCKET_SCOPE_KEY",
    "Resolver",
    "Verdict",
    "anothers_program",
    "control_group",
    "from_socket",
    "listener_verdict",
    "made_by",
    "peer_is_local_user",
    "peer_verdict",
    "set_resolver",
]
