"""Tests for the reading reduction; no Home Assistant needed.

Run from the repository root:
    python3 -m unittest discover -s "connectors/Home Assistant/tests"
"""

import importlib.util
import pathlib
import sys
import unittest

_PATH = (
    pathlib.Path(__file__).parent.parent
    / "custom_components"
    / "yourownweigh"
    / "model.py"
)
_SPEC = importlib.util.spec_from_file_location("yow_model", _PATH)
model = importlib.util.module_from_spec(_SPEC)
sys.modules["yow_model"] = model
_SPEC.loader.exec_module(model)


def reading(id, time, metrics, trusted=True, scale="Bathroom"):
    stamp = f"2026-01-01T00:00:{time:02d}.000Z"
    return {
        "id": id,
        "scale": scale,
        "ordering_time": 1767225600 + time,
        "timestamp": stamp if trusted else None,
        "received_at": stamp,
        "metrics": metrics,
    }


class LatestValues(unittest.TestCase):
    def test_each_metric_comes_from_the_newest_group_that_has_it(self):
        values = model.latest_values(
            [
                reading(1, 1, {"weight_kg": 80.0, "fat_ratio_pct": 20.0}),
                reading(3, 3, {"weight_kg": 81.5}),
                reading(2, 2, {"heart_rate_bpm": 60}),
            ]
        )
        self.assertEqual(values["weight_kg"].value, 81.5)
        self.assertEqual(values["weight_kg"].reading_id, 3)
        self.assertEqual(values["fat_ratio_pct"].value, 20.0)
        self.assertEqual(values["fat_ratio_pct"].reading_id, 1)
        self.assertEqual(values["heart_rate_bpm"].value, 60.0)

    def test_groups_with_the_same_time_are_ordered_by_id(self):
        values = model.latest_values(
            [reading(5, 1, {"weight_kg": 70.0}), reading(6, 1, {"weight_kg": 71.0})]
        )
        self.assertEqual(values["weight_kg"].reading_id, 6)

    def test_untrusted_clock_uses_the_receive_time(self):
        values = model.latest_values([reading(1, 4, {"weight_kg": 70.0}, trusted=False)])
        self.assertEqual(values["weight_kg"].measured_at, "2026-01-01T00:00:04.000Z")

    def test_non_numbers_and_missing_metrics_are_ignored(self):
        values = model.latest_values(
            [
                {**reading(1, 1, None)},
                reading(2, 2, {"weight_kg": None, "bone_mass_kg": True, "x": "1"}),
            ]
        )
        self.assertEqual(values, {})


class Merge(unittest.TestCase):
    def test_newer_replaces_older_and_older_never_replaces_newer(self):
        person = model.Person(1, "Alex")
        person = model.merge(person, [reading(9, 9, {"weight_kg": 82.0})])
        person = model.merge(
            person,
            [reading(2, 2, {"weight_kg": 79.0, "fat_mass_kg": 15.0})],
        )
        self.assertEqual(person.values["weight_kg"].value, 82.0)
        self.assertEqual(person.values["fat_mass_kg"].value, 15.0)
        self.assertEqual(person.last_measured, "2026-01-01T00:00:09.000Z")
        person = model.merge(person, [reading(10, 10, {"weight_kg": 81.0})])
        self.assertEqual(person.values["weight_kg"].value, 81.0)

    def test_no_readings_keeps_what_was_known(self):
        person = model.merge(model.Person(1, "Alex"), [])
        self.assertEqual(person.values, {})
        self.assertIsNone(person.last_measured)

    def test_missing_metrics(self):
        person = model.merge(
            model.Person(1, "Alex"), [reading(1, 1, {"weight_kg": 80.0})]
        )
        page = {"available_metrics": [{"key": "weight_kg"}, {"key": "heart_rate_bpm"}]}
        self.assertEqual(model.missing_metrics(page, person), {"heart_rate_bpm"})


if __name__ == "__main__":
    unittest.main()
