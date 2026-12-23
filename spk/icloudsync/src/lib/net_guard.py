"""
Network guard — where users may have the server send notifications.

The server reaches the NAS itself and the whole local network, also from
where a user could not. Administrators may use any address, for example an
ntfy or mail server at home. Everybody else is limited to public addresses,
and learns nothing about why a connection failed.
"""
import ipaddress
import smtplib
import socket

REFUSED = "The server cannot be reached, or only administrators may use it (local network)"

_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class NotAllowed(Exception):
    def __init__(self):
        super().__init__(REFUSED)


def is_public(address):
    """True for an address on the internet."""
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6:
        # IPv4 addresses in IPv6 form count as what they stand for
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip.sixtofour:
            ip = ip.sixtofour
        elif ip in _NAT64:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip.is_global and not ip.is_multicast


def _connect(address, timeout, source_address=None):
    """socket.create_connection for public addresses only. The name is looked
    up once and the result used, so it cannot change after the check."""
    host, port = address
    try:
        found = socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM)
        if not found or not all(is_public(a[4][0]) for a in found):
            raise NotAllowed()
    except (OSError, UnicodeError):
        raise NotAllowed() from None
    for family, kind, proto, _name, target in found:
        sock = socket.socket(family, kind, proto)
        try:
            if isinstance(timeout, (int, float)):
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(target)
            return sock
        except OSError:
            sock.close()
    raise NotAllowed()


class PublicSMTP(smtplib.SMTP):
    def _get_socket(self, host, port, timeout):
        return _connect((host, port), timeout, self.source_address)


class PublicSMTP_SSL(smtplib.SMTP_SSL):
    def _get_socket(self, host, port, timeout):
        return self.context.wrap_socket(_connect((host, port), timeout, self.source_address),
                                        server_hostname=self._host)


def public_session():
    """A requests session that only connects to public addresses."""
    import requests
    from requests.adapters import HTTPAdapter
    from urllib3.connection import HTTPConnection, HTTPSConnection
    from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

    class Http(HTTPConnection):
        def _new_conn(self):
            return _connect((self.host, self.port), self.timeout)

    class Https(HTTPSConnection):
        def _new_conn(self):
            return _connect((self.host, self.port), self.timeout)

    class HttpPool(HTTPConnectionPool):
        ConnectionCls = Http

    class HttpsPool(HTTPSConnectionPool):
        ConnectionCls = Https

    class Adapter(HTTPAdapter):
        def init_poolmanager(self, *args, **kwargs):
            super().init_poolmanager(*args, **kwargs)
            self.poolmanager.pool_classes_by_scheme = {"http": HttpPool, "https": HttpsPool}

    session = requests.Session()
    session.trust_env = False  # a proxy would connect in our place
    session.mount("http://", Adapter())
    session.mount("https://", Adapter())
    return session
