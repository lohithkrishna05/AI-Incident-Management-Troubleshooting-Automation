"""Hide secrets in log text before it leaves this computer.

Patterns catch the common shapes of secrets, not every one. Lines are never added or
removed, so line numbers still match the original log.
"""

import re

SECRET_NAME = (
    r"(?:password|passwd|passphrase|pwd|secret|token|api[_-]?key|access[_-]?key"
    r"|private[_-]?key|credentials?|authorization|cookie|session[_-]?id)"
)

PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]{0,30}PRIVATE KEY-----.*?(?:-----END [A-Z ]{0,30}PRIVATE KEY-----|\Z)", re.DOTALL
)

REPLACEMENTS = [
    # Authorization: Bearer abc123
    (re.compile(r"\b(Bearer|Basic)\s+[\w.~+/=-]{8,}", re.I), r"\1 [hidden]"),
    # postgresql://user:password@host
    (re.compile(r"(://[^\s:/@]{0,100}:)[^\s/]{1,200}@"), r"\1[hidden]@"),
    # password=abc   "api_key": "abc"   token: abc
    (
        re.compile(
            rf"({SECRET_NAME}(?:_\w{{1,40}})?[\"']?\s{{0,5}}[:=]\s{{0,5}})"
            r"(?!(?:Bearer|Basic) \[hidden\])(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s,;&)}\]]+)",
            re.I,
        ),
        r"\1[hidden]",
    ),
    # Tokens that are recognisable on their own: JWT, AWS, GitHub, Slack, Google, sk-...
    (
        re.compile(
            r"\b(?:eyJ[\w-]{5,}\.[\w-]+\.[\w-]*|(?:AKIA|ASIA)[A-Z0-9]{16}|gh[pousr]_\w{20,}"
            r"|github_pat_\w{20,}|xox[a-z]-[\w-]{10,}|AIza[\w-]{30,}|sk-[\w-]{16,})"
        ),
        "[hidden]",
    ),
    # name@example.com
    (re.compile(r"\b[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{1,63})+"), "[email hidden]"),
]

LONG_NUMBER = re.compile(r"(?<![\d.-])\d(?:[ -]?\d){12,18}(?![\d-])")


def hide_secrets(text: str) -> str:
    text = PRIVATE_KEY.sub(lambda m: "[hidden]" + "\n" * m[0].count("\n"), text)
    for pattern, replacement in REPLACEMENTS:
        text = pattern.sub(replacement, text)
    return LONG_NUMBER.sub(lambda m: "[card hidden]" if is_card_number(m[0]) else m[0], text)


def is_card_number(text: str) -> bool:
    """Check the last digit of a payment card number, known as the Luhn check."""
    total = 0
    for position, digit in enumerate(reversed([int(c) for c in text if c.isdigit()])):
        if position % 2:
            digit = digit * 2 - 9 if digit > 4 else digit * 2
        total += digit
    return total % 10 == 0
