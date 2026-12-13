"""Reduce Readings API responses to the latest value of each metric.

Kept free of Home Assistant imports so it can be tested on its own.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Value:
    """The most recent value of one metric and the reading it came from."""

    value: float
    measured_at: str
    scale: str | None
    reading_id: int


@dataclass
class Person:
    """One YourOwnWeigh user with the latest value of every metric seen."""

    id: int
    name: str
    short_name: str | None = None
    values: dict[str, Value] = field(default_factory=dict)
    last_measured: str | None = None


def measured_at(reading: dict[str, Any]) -> str:
    """Time of a reading: the scale's clock when trusted, else when it arrived."""
    return reading.get("timestamp") or reading["received_at"]


def _order(reading: dict[str, Any]) -> tuple[int, int]:
    return (int(reading.get("ordering_time") or 0), int(reading.get("id") or 0))


def latest_values(readings: list[dict[str, Any]]) -> dict[str, Value]:
    """Newest value per metric. A weigh-in can arrive as several groups, and a
    group without a metric (weight only, heart rate only) says nothing about it,
    so each metric is taken from the newest group that contains it."""
    found: dict[str, Value] = {}
    for reading in sorted(readings, key=_order, reverse=True):
        for key, value in (reading.get("metrics") or {}).items():
            if key in found or isinstance(value, bool):
                continue
            if isinstance(value, (int, float)):
                found[key] = Value(
                    float(value),
                    measured_at(reading),
                    reading.get("scale"),
                    int(reading["id"]),
                )
    return found


def merge(person: Person, readings: list[dict[str, Any]]) -> Person:
    """Fold a page of readings into what is already known about a person.

    A newer reading replaces a value; an older one never does, so a short page
    of recent readings can be merged into values found by a longer search."""
    values = dict(person.values)
    for key, new in latest_values(readings).items():
        old = values.get(key)
        if old is None or (new.measured_at, new.reading_id) >= (
            old.measured_at,
            old.reading_id,
        ):
            values[key] = new
    times = [v.measured_at for v in values.values()]
    return Person(
        person.id,
        person.name,
        person.short_name,
        values,
        max(times) if times else person.last_measured,
    )


def missing_metrics(page: dict[str, Any], person: Person) -> set[str]:
    """Metrics the server says this user has that we have not found yet."""
    return {
        m["key"] for m in page.get("available_metrics") or [] if "key" in m
    } - set(person.values)
