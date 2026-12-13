"""Tests for the shared data types' helper functions."""

from conftest import make_status
from home_media_hub.models import distinct_names, with_distinct_names


def test_unique_names_are_unchanged():
    assert distinct_names({"SER1": "p2", "SER2": "es1"}) == {"SER1": "p2", "SER2": "es1"}


def test_shared_names_get_the_end_of_their_serials():
    names = distinct_names({"AB63367JD3A59": "es2", "AB63367RD00D9": "es2", "X1": "p2"})
    assert names == {"AB63367JD3A59": "es2 (D3A59)", "AB63367RD00D9": "es2 (D00D9)", "X1": "p2"}


def test_empty_input_gives_empty_output():
    assert distinct_names({}) == {}


def test_with_distinct_names_relabels_statuses_without_changing_anything_else():
    first = make_status(device_id="AB63367JD3A59", name="es2", battery_percent=25)
    second = make_status(device_id="AB63367RD00D9", name="es2", battery_percent=90)
    relabelled = with_distinct_names([first, second])
    assert [s.name for s in relabelled] == ["es2 (D3A59)", "es2 (D00D9)"]
    assert [s.battery_percent for s in relabelled] == [25, 90]
    assert first.name == "es2"  # the originals are not modified
