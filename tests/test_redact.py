import pytest

from app.redact import hide_secrets


@pytest.mark.parametrize(
    "text, secret",
    [
        ("login failed password=hunter2 user=bob", "hunter2"),
        ('{"api_key": "abc 123", "id": 5}', "abc 123"),
        ("DB_PASSWORD: s3cret!", "s3cret!"),
        ("client_secret = 'x y z'", "x y z"),
        ("Authorization: Bearer abc.def-123456", "abc.def-123456"),
        ("GET /pay?token=zzz999&order=4", "zzz999"),
        ("connect postgresql://app:p@ss@db:5432/shop", "p@ss"),
        ("jwt eyJhbGciOiJI.eyJzdWIiOiIx.c2lnbmF0dXJl end", "eyJzdWIiOiIx"),
        ("key AKIAIOSFODNN7EXAMPLE used", "AKIAIOSFODNN7EXAMPLE"),
        ("sent to jane.doe@example.co.in ok", "jane.doe"),
        ("card 4111 1111 1111 1111 declined", "4111"),
    ],
)
def test_secrets_are_hidden(text, secret):
    hidden = hide_secrets(text)
    assert secret not in hidden
    assert "hidden]" in hidden


@pytest.mark.parametrize(
    "text",
    [
        "2026-12-27 10:15:06,017 ERROR payments: Could not save charge for order 48213",
        "TimeoutError: no response from db:5432 after 5 seconds",
        "jwt.InvalidTokenError: Signature has expired",
        "KeyError: 'password'",
        "order 1234567890123456 failed",  # long, but not a card number
        'File "/srv/app/tokens.py", line 8, in refresh_token',
    ],
)
def test_useful_text_is_kept(text):
    assert hide_secrets(text) == text


def test_text_around_a_secret_is_kept():
    assert hide_secrets("token=abc&order=4") == "token=[hidden]&order=4"
    assert hide_secrets("postgresql://app:pw@db:5432") == "postgresql://app:[hidden]@db:5432"


def test_private_key_keeps_line_numbers():
    text = "a\n-----BEGIN RSA PRIVATE KEY-----\nMIIabc\n-----END RSA PRIVATE KEY-----\nb"
    hidden = hide_secrets(text)
    assert "MIIabc" not in hidden
    assert hidden.split("\n")[4] == "b"
