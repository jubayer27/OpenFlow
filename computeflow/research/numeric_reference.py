"""Independent decimal-only reference scorer for offline agreement checks.

Uses manual token validation and rational arithmetic, not the runtime regex/parser.
Fractions, units, scientific notation and ambiguous prose are deliberately unsupported.
"""

from fractions import Fraction


def reference_number(value: str) -> Fraction:
    if not isinstance(value, str):
        raise TypeError("Reference numeric input must be text")
    token = value.rpartition("####")[2].strip() if "####" in value else value.strip()
    sign = -1 if token.startswith("-") else 1
    if token.startswith(("+", "-")):
        token = token[1:]
    parts = token.split(".")
    if len(parts) > 2:
        raise ValueError("Invalid decimal")
    whole = parts[0]
    fraction = parts[1] if len(parts) == 2 else ""
    if not whole and not fraction:
        raise ValueError("Empty number")
    if "," in whole:
        groups = whole.split(",")
        if not 1 <= len(groups[0]) <= 3 or any(len(g) != 3 for g in groups[1:]):
            raise ValueError("Invalid thousands grouping")
        whole = "".join(groups)
    if any(c not in "0123456789" for c in whole + fraction):
        raise ValueError("Unsupported numeric characters")
    return sign * Fraction(int((whole or "0") + fraction), 10 ** len(fraction))


def reference_score(answer: str | None, label: str) -> int:
    try:
        return int(reference_number(answer) == reference_number(label))
    except (ValueError, TypeError):
        return 0
