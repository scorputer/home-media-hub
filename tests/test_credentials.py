"""Tests for the hidden-character credential check."""

import pytest

from home_media_hub.credentials import (
    UnusualCharacter,
    credential_problems,
    find_unusual_characters,
)

EMAIL = "user@example.com"


@pytest.mark.parametrize("password", [
    "Sun$hine99",            # Characters PowerShell mangles in double quotes are fine here.
    "correct horse battery",  # Ordinary spaces inside a password are allowed.
    "Pässwörd-ß-Ж",          # Letters from other alphabets are allowed.
    "`back`tick'quote\"",
])
def test_normal_passwords_have_no_problems(password):
    assert credential_problems(EMAIL, password) == []


@pytest.mark.parametrize("password, expected", [
    # (password, the problem sentences we expect)
    ("secret ", ["Password starts or ends with a space or other blank character."]),
    (" secret", ["Password starts or ends with a space or other blank character."]),
    ("secret ", [
        "Password starts or ends with a space or other blank character.",
        "Password contains an invisible character: U+00A0 NO-BREAK SPACE at position 7.",
    ]),
    ("sec​ret", [
        "Password contains an invisible character: U+200B ZERO WIDTH SPACE at position 4.",
    ]),
    ("﻿secret", [
        "Password contains an invisible character: U+FEFF ZERO WIDTH NO-BREAK SPACE "
        "at position 1.",
    ]),
    ("secret\n", [
        "Password starts or ends with a space or other blank character.",
        "Password contains an invisible character: U+000A CONTROL CHARACTER at position 7.",
    ]),
])
def test_hidden_characters_in_password_are_reported(password, expected):
    assert credential_problems(EMAIL, password) == expected


def test_problem_messages_never_contain_the_password():
    password = "TopSecret "
    for problem in credential_problems(EMAIL, password):
        assert "TopSecret" not in problem


def test_username_is_checked_too():
    assert credential_problems("user​@example.com", "fine") == [
        "Username contains an invisible character: U+200B ZERO WIDTH SPACE at position 5.",
    ]


def test_password_check_can_be_skipped_but_username_is_still_checked():
    assert credential_problems(EMAIL, "secret ", check_password=False) == []
    assert credential_problems("​" + EMAIL, "secret ", check_password=False) != []


def test_missing_password_is_not_reported_here():
    # A missing password is reported elsewhere with its own clear message.
    assert credential_problems(EMAIL, None) == []
    assert credential_problems(EMAIL, "") == []


def test_find_unusual_characters_details():
    assert find_unusual_characters("a\tb") == [
        UnusualCharacter(position=2, codepoint="U+0009", name="CONTROL CHARACTER"),
    ]
    assert find_unusual_characters("plain text") == []


def test_describe():
    unusual = UnusualCharacter(position=3, codepoint="U+00A0", name="NO-BREAK SPACE")
    assert unusual.describe() == "U+00A0 NO-BREAK SPACE at position 3"
