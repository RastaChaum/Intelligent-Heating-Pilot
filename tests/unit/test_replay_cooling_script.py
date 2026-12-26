"""The replay of the cooling model on an exported history (#332)."""

from __future__ import annotations

import importlib.util
import json
from datetime import timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from tests.cooling_history import STOP, left

SCRIPT = Path(__file__).parents[2] / "scripts" / "replay_cooling.py"
WINDOW = "binary_sensor.room_window_state"


@pytest.fixture(scope="module")
def replay() -> ModuleType:
    spec = importlib.util.spec_from_file_location("replay_cooling", SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _export() -> list[list[dict[str, Any]]]:
    """Five nights, as the history API returns them; the window opens during the first."""
    first = STOP - timedelta(hours=2)
    outdoor = [{"entity_id": "sensor.outdoor", "state": "5.0", "last_updated": first.isoformat()}]
    window = [
        {"entity_id": WINDOW, "state": state, "last_changed": time.isoformat()}
        for state, time in (
            ("off", first),
            ("on", STOP + timedelta(hours=1)),
            ("off", STOP + timedelta(hours=9)),
        )
    ]
    climate = []
    for night in range(5):
        stop = STOP + timedelta(days=night)
        for step in range(-3, 25):
            heating = step < 0 or step == 24
            attributes = {
                "current_temperature": 20.0 if step < 0 else 5 + 15 * left(step / 4),
                "temperature": 20.0 if heating else 15.0,
                "hvac_action": "heating" if heating else "idle",
            }
            climate.append(
                {
                    "entity_id": "climate.room",
                    "state": "heat",
                    "attributes": attributes,
                    "last_updated": (stop + timedelta(minutes=15 * step)).isoformat(),
                }
            )
    return [climate, outdoor, window]


def _run(replay: ModuleType, path: Path, export: Any, *options: str) -> int:
    history = path / "history.json"
    history.write_text(json.dumps(export), encoding="utf-8")
    place = ["--latitude", "47.2", "--longitude", "-1.5"]
    return int(replay.main([str(history), *place, *options]))


def test_it_reports_each_variant(
    replay: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    options = ["--outdoor", "sensor.outdoor", "--window", f"climate.room={WINDOW}"]

    assert _run(replay, tmp_path, _export(), *options) == 0

    output = capsys.readouterr().out
    assert "as recorded: 5 nights" in output
    assert "'window_open': 1" in output
    assert "no window sensor: 5 nights" in output
    assert "no hvac_action: 5 nights" in output
    # The history follows the model exactly: every night is predicted from the others
    (errors,) = [line for line in output.splitlines() if line.startswith("  as recorded  ")]
    assert "0.00 (5)" in errors


def test_an_entity_missing_from_the_export_is_reported(
    replay: ModuleType, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _run(replay, tmp_path, _export(), "--outdoor", "sensor.other") == 1
    assert "sensor.other" in capsys.readouterr().err


def test_a_mapping_of_entities_is_accepted(replay: ModuleType) -> None:
    states = [{"state": "5", "last_changed": STOP.isoformat()}]

    assert list(replay.states_by_entity({"sensor.outdoor": states})) == ["sensor.outdoor"]
