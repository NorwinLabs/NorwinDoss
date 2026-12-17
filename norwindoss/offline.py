"""Hard offline guard: refuse any network traffic that leaves this machine.

Once installed it blocks, for the whole process:
  * connections to non-loopback addresses (connect, connect_ex),
  * datagrams sent to non-loopback addresses (sendto, sendmsg), e.g. UDP,
  * DNS lookups of anything but "localhost" or an IP literal, because resolving
    a name already sends a query out to the network.
"""

import ipaddress
import socket

_installed = False
_orig_connect = socket.socket.connect
_orig_connect_ex = socket.socket.connect_ex
_orig_sendto = socket.socket.sendto
_orig_sendmsg = getattr(socket.socket, "sendmsg", None)  # missing on some platforms
_orig_getaddrinfo = socket.getaddrinfo
_orig_gethostbyname = socket.gethostbyname
_orig_gethostbyname_ex = socket.gethostbyname_ex
_orig_gethostbyaddr = socket.gethostbyaddr

_LOCAL_NAMES = ("localhost", "localhost.", "")


class OfflineError(OSError):
    """Raised when code tries to reach a non-local address."""


def _host_text(host) -> str:
    if isinstance(host, (bytes, bytearray)):
        host = bytes(host).decode("ascii", "replace")
    return str(host).strip().lower()


def _ip(host: str):
    try:
        return ipaddress.ip_address(host.split("%", 1)[0])  # drop an IPv6 scope id
    except ValueError:
        return None


def _is_local(address):
    # AF_UNIX addresses are str/bytes paths; always local.
    if not isinstance(address, tuple):
        return True
    host = _host_text(address[0])
    if host in _LOCAL_NAMES:
        return True
    ip = _ip(host)
    return bool(ip and ip.is_loopback)  # a hostname needing DNS is never allowed


def _lookup_allowed(host) -> bool:
    """A lookup can't leave the machine for no host, localhost or an IP literal."""
    if host is None:
        return True
    host = _host_text(host)
    return host in _LOCAL_NAMES or _ip(host) is not None


def _check(address):
    if not _is_local(address):
        raise OfflineError(f"Offline mode: blocked connection to {address!r}")


def _check_lookup(host):
    if not _lookup_allowed(host):
        raise OfflineError(f"Offline mode: blocked DNS lookup of {host!r}")


def install():
    """Block all non-loopback network traffic for this process."""
    global _installed
    if _installed:
        return
    _installed = True

    def connect(self, address):
        _check(address)
        return _orig_connect(self, address)

    def connect_ex(self, address):
        _check(address)
        return _orig_connect_ex(self, address)

    def sendto(self, data, *args):
        # sendto(data, address) or sendto(data, flags, address)
        if args:
            _check(args[-1])
        return _orig_sendto(self, data, *args)

    def sendmsg(self, buffers, *args):
        # sendmsg(buffers[, ancdata[, flags[, address]]])
        if len(args) >= 3 and args[2] is not None:
            _check(args[2])
        return _orig_sendmsg(self, buffers, *args)

    def getaddrinfo(host, *args, **kwargs):
        _check_lookup(host)
        return _orig_getaddrinfo(host, *args, **kwargs)

    def gethostbyname(host):
        _check_lookup(host)
        return _orig_gethostbyname(host)

    def gethostbyname_ex(host):
        _check_lookup(host)
        return _orig_gethostbyname_ex(host)

    def gethostbyaddr(host):
        # A reverse lookup of anything but loopback asks a DNS server too.
        if not _is_local((host, 0)):
            raise OfflineError(f"Offline mode: blocked reverse DNS lookup of {host!r}")
        return _orig_gethostbyaddr(host)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.socket.sendto = sendto
    if _orig_sendmsg is not None:
        socket.socket.sendmsg = sendmsg
    socket.getaddrinfo = getaddrinfo
    socket.gethostbyname = gethostbyname
    socket.gethostbyname_ex = gethostbyname_ex
    socket.gethostbyaddr = gethostbyaddr
