"""Block non-loopback TCP connections in child Python processes."""

import os

if os.environ.get("DONEPROOF_OFFLINE") == "1":
    import ipaddress
    import socket

    _LOCAL_NAMES = {"localhost", "127.0.0.1", "::1", "0.0.0.0", "::", ""}
    _ERRNO = 101 if os.name != "nt" else 10013
    _MESSAGE = "network disabled by DoneProof (--no-network)"

    def _is_local(address):
        if isinstance(address, (str, bytes)):
            return True
        if isinstance(address, tuple) and address:
            host = str(address[0])
            if host in _LOCAL_NAMES:
                return True
            try:
                return ipaddress.ip_address(host).is_loopback
            except ValueError:
                return False
        return False

    def _guard(sock, address):
        if sock.family in (socket.AF_INET, socket.AF_INET6) and not _is_local(address):
            raise OSError(_ERRNO, _MESSAGE)

    _orig_connect = socket.socket.connect
    _orig_connect_ex = socket.socket.connect_ex
    _orig_sendto = socket.socket.sendto

    def connect(self, address):
        _guard(self, address)
        return _orig_connect(self, address)

    def connect_ex(self, address):
        _guard(self, address)
        return _orig_connect_ex(self, address)

    def sendto(self, data, *args):
        address = args[-1] if args else None
        if address is not None:
            _guard(self, address)
        return _orig_sendto(self, data, *args)

    socket.socket.connect = connect
    socket.socket.connect_ex = connect_ex
    socket.socket.sendto = sendto
