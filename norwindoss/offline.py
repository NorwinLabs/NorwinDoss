"""Hard offline guard: refuse any socket connection that leaves this machine."""

import ipaddress
import socket

_installed = False
_orig_connect = socket.socket.connect
_orig_connect_ex = socket.socket.connect_ex


class OfflineError(OSError):
    """Raised when code tries to reach a non-local address."""


def _is_local(address):
    # AF_UNIX addresses are str/bytes paths; always local.
    if not isinstance(address, tuple):
        return True
    host = address[0]
    if host in ("localhost", ""):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False  # a hostname needing DNS is never allowed


def _check(address):
    if not _is_local(address):
        raise OfflineError(f"Offline mode: blocked connection to {address!r}")


def install():
    """Block all non-loopback outbound connections for this process."""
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

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
