"""Outbound URL check. No tool of the agent fetches an arbitrary URL today (Jira is read-only on allow-listed hosts, the model API is the CLI's own).
This module is the single check any future fetch must call: https only, a host name (never an IP literal), no credentials in the URL, no internal
or link-local address after DNS resolution, and a host on the allow-list when one is given.
"""
from __future__ import annotations

import fnmatch
import ipaddress
import socket
from typing import Iterable, Optional
from urllib.parse import urlparse


class UrlRefused(ValueError):
    pass


def _private(ip: str) -> bool:
    a = ipaddress.ip_address(ip)
    return a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved or a.is_unspecified


def assert_public_url(url: str, allow_hosts: Optional[Iterable[str]] = None, resolve: bool = True) -> str:
    u = urlparse(str(url or "").strip())
    if u.scheme != "https":
        raise UrlRefused("Only https addresses are allowed.")
    host = (u.hostname or "").lower()
    if not host or u.username or u.password:
        raise UrlRefused("The address has no host or carries credentials.")
    try:
        ipaddress.ip_address(host)
        raise UrlRefused("An IP address is not allowed; use a host name.")
    except ValueError as exc:
        if isinstance(exc, UrlRefused):
            raise
    if host in ("localhost",) or host.endswith((".local", ".internal", ".localhost", ".lan")):
        raise UrlRefused("Internal host names are not allowed.")
    if allow_hosts is not None and not any(fnmatch.fnmatch(host, p.lower()) for p in allow_hosts):
        raise UrlRefused("That host is not on the allowed list.")
    if resolve:
        try:
            infos = socket.getaddrinfo(host, u.port or 443, proto=socket.IPPROTO_TCP)
        except OSError as exc:
            raise UrlRefused("The host could not be resolved.") from exc
        for info in infos:
            if _private(info[4][0]):
                raise UrlRefused("The host resolves to an internal address.")
    return u.geturl()
