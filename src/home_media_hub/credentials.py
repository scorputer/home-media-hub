"""Spot credential problems *before* contacting Arlo.

Why this exists
---------------
A password copied from a password manager or web page can carry
characters you cannot see: a trailing space, a non-breaking space, or a
"zero-width" character. Printing the password looks perfect, yet Arlo
rejects it. Worse, pyaarlo retries a rejected sign-in up to three times,
and repeated failures can get an Arlo account temporarily locked.

So we check locally first, and refuse to sign in if something looks wrong.

What counts as a problem
------------------------
* Leading or trailing whitespace of any kind.
* Any character that is invisible or unusual in a password:
  control characters (e.g. a newline), "format" characters (e.g. U+200B
  ZERO WIDTH SPACE, U+FEFF byte order mark) and any space other than the
  ordinary space bar character (e.g. U+00A0 NO-BREAK SPACE).

Ordinary letters from other alphabets (``é``, ``ß``, ``Ж`` ...) are fine.

Privacy: problem messages describe *where* and *what kind* of character
was found, never the password's actual characters.
"""

import unicodedata
from dataclasses import dataclass

# Unicode "general categories" we treat as suspicious. Each character in
# Unicode belongs to one category; see https://www.unicode.org/reports/tr44/
_SUSPICIOUS_CATEGORIES = {
    "Cc",  # Control characters: tab, newline, carriage return, ...
    "Cf",  # Format characters: zero-width space, byte order mark, ...
    "Zl",  # Line separator
    "Zp",  # Paragraph separator
    "Zs",  # Space separators (we allow only the ordinary space, U+0020)
}
_ORDINARY_SPACE = " "


@dataclass(frozen=True)
class UnusualCharacter:
    """An invisible or unusual character found in some text."""

    position: int   # 1-based, as a person would count.
    codepoint: str  # e.g. "U+00A0"
    name: str       # e.g. "NO-BREAK SPACE"

    def describe(self):
        """Return a short human-readable description."""
        return f"{self.codepoint} {self.name} at position {self.position}"


def find_unusual_characters(text):
    """Return every invisible or unusual character in ``text``."""
    found = []
    for index, char in enumerate(text, start=1):
        if char == _ORDINARY_SPACE:
            continue  # A normal space inside a password is legitimate.
        if unicodedata.category(char) in _SUSPICIOUS_CATEGORIES:
            found.append(UnusualCharacter(
                position=index,
                codepoint=f"U+{ord(char):04X}",
                # Control characters have no official name, hence the fallback.
                name=unicodedata.name(char, "CONTROL CHARACTER"),
            ))
    return found


def _problems_for(label, text):
    """Return problem sentences for one credential (``label`` names it)."""
    problems = []
    if text != text.strip():
        problems.append(f"{label} starts or ends with a space or other blank character.")
    for unusual in find_unusual_characters(text):
        problems.append(f"{label} contains an invisible character: {unusual.describe()}.")
    return problems


def credential_problems(username, password, check_password=True):
    """Return a list of problem sentences (empty means "looks fine").

    :param username: The Arlo email from the config file.
    :param password: The Arlo password, or None if not set.
    :param check_password: False skips the password checks (for the rare
        password that genuinely contains such characters).
    """
    problems = _problems_for("Username", username)
    if check_password and password:
        problems.extend(_problems_for("Password", password))
    return problems
