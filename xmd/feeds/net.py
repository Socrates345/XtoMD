"""Only the public internet: the guard every feed request goes through.

A feed's address comes from your list, but where it leads does not: a redirect, or a name that resolves to an
address inside the VPS's network (a cloud's metadata service at 169.254.169.254, a router, localhost), would let a
feed read what only the machine itself may. So every name is resolved here, every address it resolves to must be a
public one, and the request then goes to the very address that was checked (with the name kept for TLS and the Host
header), so a second, different answer from DNS (rebinding) can't slip in between the check and the connection.
Every redirect hop goes through the same check.
"""

from __future__ import annotations

import ipaddress
import socket
from typing import Callable

import httpx

# IPv6 ranges that carry an IPv4 address inside: judged by the IPv4 one, or refused outright
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_NAT64_LOCAL = ipaddress.ip_network("64:ff9b:1::/48")
_6TO4 = ipaddress.ip_network("2002::/16")

Resolver = Callable[[str, int], list[str]]


class Blocked(Exception):
    """The address is not one a feed may be fetched from."""


def is_public(ip: str) -> bool:
    """Whether `ip` is an address on the public internet: not private, loopback, link-local, multicast, reserved,
    shared (CGNAT) or unspecified, and not one of those wrapped in an IPv6 address."""
    address = ipaddress.ip_address(ip)
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped is not None:
            return is_public(str(address.ipv4_mapped))
        if address in _NAT64 or address in _NAT64_LOCAL or address in _6TO4:
            return False
    return address.is_global and not address.is_multicast


def resolve(host: str, port: int) -> list[str]:
    """Every address `host` resolves to (the system resolver), without duplicates, in its order."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise httpx.ConnectError(f"cannot resolve {host}") from exc
    return list(dict.fromkeys(info[4][0] for info in infos))


def pinned_request(client: httpx.Client, url: httpx.URL, headers: dict[str, str],
                   resolver: Resolver = resolve) -> httpx.Request:
    """A GET for `url` aimed at an address checked to be public: the URL carries that address, the Host header and
    TLS (SNI and the certificate check) carry the name. Blocked if the name resolves to any address that is not
    public: one bad answer is enough to refuse, since the system may pick any of them."""
    host = url.host
    port = url.port or (443 if url.scheme == "https" else 80)
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    addresses = [str(literal)] if literal else resolver(host, port)
    if not addresses or not all(is_public(a) for a in addresses):
        raise Blocked(host)
    wire = url.copy_with(host=addresses[0])
    request = client.build_request("GET", wire, headers={**headers, "Host": url.netloc.decode("ascii")})
    if url.scheme == "https" and not literal:
        request.extensions["sni_hostname"] = host
    return request
