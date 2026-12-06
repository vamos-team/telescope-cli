from __future__ import annotations

import pytest

from telescope_cli import labels


def test_merge() -> None:
    assert labels.merge(["public", "public"]) == "public"
    assert labels.merge(["public", "internal", "public"]) == "internal"
    assert labels.merge(["internal"]) == "internal"


def test_merge_empty_is_error() -> None:
    with pytest.raises(ValueError):
        labels.merge([])


def test_merge_rejects_unknown() -> None:
    with pytest.raises(ValueError):
        labels.merge(["public", "secret"])
    with pytest.raises(ValueError):
        labels.merge([None])  # type: ignore[list-item]


def test_for_input() -> None:
    assert labels.for_input("external") == "public"
    assert labels.for_input("local") == "internal"
    with pytest.raises(ValueError):
        labels.for_input("hybrid")


def test_notes_is_internal() -> None:
    assert labels.NOTES == "internal"
