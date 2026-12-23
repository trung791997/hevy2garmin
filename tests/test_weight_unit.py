"""The saved display unit reaches the Garmin description on every Python path (#874)."""

from __future__ import annotations

import copy
import json
from unittest.mock import MagicMock, patch

import pytest

from hevy2garmin.config import display_weight_unit, load_config
from hevy2garmin.garmin import generate_description
from hevy2garmin.merge import MergeResult, _apply_name_and_description
from hevy2garmin.sync import sync_one_workout

WORKOUT = {
    "id": "w1",
    "title": "Strength",
    "start_time": "2026-06-15T10:00:00Z",
    "end_time": "2026-06-15T11:00:00Z",
    "exercises": [
        {
            "title": "Row (50kg machine)",
            "sets": [{"type": "normal", "weight_kg": 83.91458845, "reps": 5}],
        },
        {
            "title": "Run",
            "sets": [{"type": "normal", "distance_meters": 1000, "duration_seconds": 300}],
        },
    ],
}
POUNDS = {"display_units": {"weight": "lb"}}


def test_description_in_pounds_changes_only_the_weight() -> None:
    before = copy.deepcopy(WORKOUT)
    metric = generate_description(WORKOUT, calories=300, avg_hr=120)
    pounds = generate_description(WORKOUT, calories=300, avg_hr=120, weight_unit="lb")
    assert "• Row (50kg machine): 1 set · 83.9kg × 5" in metric
    assert "• Row (50kg machine): 1 set · 185.0 lbs × 5" in pounds
    assert pounds == metric.replace("83.9kg", "185.0 lbs")
    assert WORKOUT == before


@pytest.mark.parametrize(
    ("config", "unit"),
    [
        (POUNDS, "lb"),
        ({"display_units": {"weight": "kg"}}, "kg"),
        ({"display_units": {"weight": "stones"}}, "kg"),
        ({"display_units": None}, "kg"),
        ({}, "kg"),
    ],
)
def test_unknown_or_missing_unit_is_kilograms(config: dict, unit: str) -> None:
    assert display_weight_unit(config) == unit


@pytest.mark.parametrize("encode", [lambda v: v, json.dumps])
def test_load_config_reads_the_unit_from_app_cache(tmp_path, encode) -> None:
    rows = {"display_units": encode({"weight": "lb"})}
    cur = MagicMock()
    cur.__enter__.return_value = cur
    result: list[dict] = []

    def execute(sql, params=None):
        # Only the keys the query names come back, as from the real table.
        result[:] = [
            {"key": k, "value": v}
            for k, v in rows.items()
            if "app_cache" in sql and f"'{k}'" in sql
        ]

    cur.execute.side_effect = execute
    cur.fetchall.side_effect = lambda: list(result)
    database = MagicMock()
    database._get_conn.return_value.__enter__.return_value.cursor.return_value = cur
    with (
        patch("hevy2garmin.config.CONFIG_FILE", tmp_path / "missing.json"),
        patch("hevy2garmin.db.get_database_url", return_value="postgres://fake"),
        patch("hevy2garmin.db.get_db", return_value=database),
    ):
        assert display_weight_unit(load_config()) == "lb"


def test_load_config_reads_the_unit_from_the_config_file(tmp_path) -> None:
    path = tmp_path / "config.json"
    path.write_text(json.dumps(POUNDS))
    with (
        patch("hevy2garmin.config.CONFIG_FILE", path),
        patch("hevy2garmin.db.get_database_url", return_value=None),
    ):
        assert display_weight_unit(load_config()) == "lb"


def test_merge_describes_the_watch_activity_in_the_unit() -> None:
    with (
        patch("hevy2garmin.merge.rename_activity"),
        patch("hevy2garmin.merge.set_description") as described,
    ):
        _apply_name_and_description(MagicMock(), 1, WORKOUT, "lb")
    assert "185.0 lbs × 5" in described.call_args.args[2]


@pytest.mark.parametrize("cfg", [POUNDS, {}])
def test_sync_passes_the_unit_to_both_merge_attempts(cfg: dict) -> None:
    with (
        patch("hevy2garmin.sync.attempt_merge") as merge,
        patch("hevy2garmin.hr.backup_activity_hr", return_value=[]),
        patch("hevy2garmin.sync._estimate_fit_stats", return_value={}),
    ):
        merge.side_effect = [
            MergeResult(merged=False, force_fresh_upload=True, delete_after_upload=4),
            MergeResult(merged=True, activity_id=4),
        ]
        sync_one_workout(WORKOUT, cfg=cfg, garmin_client=MagicMock(), database=MagicMock())
    unit = "lb" if cfg else "kg"
    assert [c.kwargs["weight_unit"] for c in merge.call_args_list] == [unit, unit]


@pytest.mark.parametrize("existing", [42, None])
def test_upload_and_existing_activity_are_described_in_pounds(existing) -> None:
    store = MagicMock()
    store.claim_pending.return_value = True
    store.known_garmin_activity_ids.return_value = []
    with (
        patch(
            "hevy2garmin.sync.generate_fit",
            return_value={"exercises": 2, "total_sets": 2, "calories": 100, "avg_hr": 90},
        ) as fit,
        patch("hevy2garmin.sync.find_activity_by_start_time", return_value=existing),
        patch("hevy2garmin.sync.activities_for_workout", return_value=[]),
        patch("hevy2garmin.sync.upload_fit", return_value={"activity_id": 43}),
        patch("hevy2garmin.sync.rename_activity"),
        patch("hevy2garmin.sync.set_description") as described,
    ):
        sync_one_workout(
            WORKOUT,
            cfg={**POUNDS, "merge_mode": False, "hr_fusion": {"enabled": False}},
            garmin_client=MagicMock(),
            database=store,
        )
    assert "185.0 lbs × 5" in described.call_args.args[2]
    # The FIT file is still built from the untouched kilogram sets.
    assert fit.call_args.args[0]["exercises"][0]["sets"][0]["weight_kg"] == 83.91458845
