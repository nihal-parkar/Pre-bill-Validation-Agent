import socket

import pytest


def test_outside_hosts_are_blocked():
    with pytest.raises(RuntimeError, match="Blocked network access"):
        socket.getaddrinfo("billguard-foundry-mrudula.openai.azure.com", 443)
    with pytest.raises(RuntimeError, match="Blocked network access"):
        socket.create_connection(("203.0.113.10", 443), timeout=1)


def test_loopback_is_still_allowed():
    assert socket.getaddrinfo("localhost", 80)
