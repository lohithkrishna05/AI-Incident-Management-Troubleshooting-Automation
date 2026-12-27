import socket

import pytest

from app import check_ai

IPV4 = (socket.AF_INET, None, None, "", ("192.0.2.1", 443))
IPV6 = (socket.AF_INET6, None, None, "", ("2001:db8::1", 443, 0, 0))


@pytest.fixture(autouse=True)
def no_env_file(monkeypatch):
    monkeypatch.setattr(check_ai, "load_dotenv", lambda: None)


def test_missing_key(monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "")
    assert check_ai.main() == 1
    assert "GEMINI_API_KEY is not set" in capsys.readouterr().out


@pytest.mark.parametrize(
    "working, result, advice",
    [
        ({"IPv4", "IPv6"}, True, False),
        ({"IPv4"}, True, True),
        ({"IPv6"}, True, False),
        (set(), False, False),
    ],
)
def test_network(monkeypatch, capsys, working, result, advice):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [IPV6, IPV4])
    monkeypatch.setattr(check_ai, "connects", lambda name, address: name in working)
    assert check_ai.network_works() is result
    assert ("gai.conf" in capsys.readouterr().out) is advice


def test_unknown_address(monkeypatch, capsys):
    def fail(*args, **kwargs):
        raise socket.gaierror("not found")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    assert check_ai.network_works() is False
    assert "internet connection" in capsys.readouterr().out


def test_key_is_never_printed(monkeypatch, capsys):
    monkeypatch.setenv("GEMINI_API_KEY", "very-secret")
    monkeypatch.setattr(check_ai, "network_works", lambda: False)
    monkeypatch.setattr("urllib.request.getproxies", dict)
    assert check_ai.main() == 1
    assert "very-secret" not in capsys.readouterr().out
