"""A fake internet for the feeds' tests: names resolve to addresses we choose, and each request is answered by the
site its Host header names. No test here touches the network."""

from __future__ import annotations

import gzip
from pathlib import Path

import httpx

FIXTURES = Path(__file__).resolve().parent / "fixtures"
PUBLIC = {  # name -> the address it resolves to (documentation-range addresses are not "public"; these are)
    "blog.example.org": "93.184.216.34", "atom.example.net": "93.184.216.35", "example.substack.com": "93.184.216.36",
    "www.example.com": "93.184.216.37", "moved.example.org": "93.184.216.38", "slow.example.org": "93.184.216.39",
    "inside.example.org": "10.0.0.5", "metadata.example.org": "169.254.169.254", "mixed.example.org": "93.184.216.40",
}


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def resolver(host: str, port: int) -> list[str]:
    if host == "mixed.example.org":
        return ["93.184.216.40", "127.0.0.1"]  # one good answer and one bad: refused
    if host not in PUBLIC:
        raise httpx.ConnectError(f"cannot resolve {host}")
    return [PUBLIC[host]]


class Web:
    """Sites keyed by Host: path -> handler(request) -> httpx.Response. Records every request it sees."""

    def __init__(self):
        self.sites: dict[str, dict[str, object]] = {}
        self.seen: list[httpx.Request] = []

    def add(self, host: str, path: str, answer) -> None:
        self.sites.setdefault(host, {})[path] = answer

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        host = request.headers["host"].split(":")[0]
        assert request.url.host == PUBLIC[host], "the request must go to the address that was checked"
        answer = self.sites.get(host, {}).get(request.url.raw_path.decode())
        if answer is None:
            return httpx.Response(404)
        return answer(request) if callable(answer) else answer

    def client(self) -> httpx.Client:
        from xmd.feeds.fetch import new_client

        return new_client(transport=httpx.MockTransport(self))


def feed(body: bytes, **headers) -> httpx.Response:
    return httpx.Response(200, content=body, headers={"content-type": "application/rss+xml", **headers})


def gzipped(body: bytes) -> httpx.Response:
    return httpx.Response(200, content=gzip.compress(body), headers={"content-encoding": "gzip"})
