"""Tests of how the IHP card is served and loaded (#329)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL

from custom_components.intelligent_heating_pilot.infrastructure import frontend_registration
from custom_components.intelligent_heating_pilot.infrastructure.frontend_registration import (
    CARD_MODULE,
    DATA_FRONTEND_REGISTERED,
    FRONTEND_DIR,
    async_register_frontend,
)

VERSION = "9.9.9"
# Every card file together: no third-party library, no build output (#329). Raised from
# 120 kB for the comparison of the cycle detection modes (#351), about 12 kB of card code.
SIZE_BUDGET_BYTES = 140_000


def _hass(with_frontend: bool = True) -> Mock:
    hass = Mock()
    hass.data = {DATA_EXTRA_MODULE_URL: set()} if with_frontend else {}
    hass.http.async_register_static_paths = AsyncMock()
    return hass


def _patched_version():
    return patch.object(
        frontend_registration,
        "async_get_integration",
        AsyncMock(return_value=Mock(version=VERSION)),
    )


async def test_card_is_served_under_a_versioned_path_and_loaded() -> None:
    hass = _hass()
    with _patched_version():
        await async_register_frontend(hass)

    (configs,) = hass.http.async_register_static_paths.await_args.args
    assert configs[0].url_path == f"/intelligent_heating_pilot/frontend/{VERSION}"
    assert Path(configs[0].path) == FRONTEND_DIR
    assert hass.data[DATA_EXTRA_MODULE_URL] == {
        f"/intelligent_heating_pilot/frontend/{VERSION}/{CARD_MODULE}"
    }


async def test_registration_happens_once() -> None:
    hass = _hass()
    with _patched_version():
        await async_register_frontend(hass)
        await async_register_frontend(hass)

    assert hass.http.async_register_static_paths.await_count == 1
    assert hass.data[DATA_FRONTEND_REGISTERED] is True


async def test_without_frontend_the_card_is_served_but_not_loaded() -> None:
    hass = _hass(with_frontend=False)
    with _patched_version():
        await async_register_frontend(hass)

    hass.http.async_register_static_paths.assert_awaited_once()
    assert DATA_EXTRA_MODULE_URL not in hass.data


async def test_without_http_nothing_is_registered() -> None:
    hass = _hass()
    hass.http = None
    with _patched_version():
        await async_register_frontend(hass)

    assert DATA_FRONTEND_REGISTERED not in hass.data


def test_card_module_and_its_imports_exist() -> None:
    """Relative imports resolve inside the served directory, so the versioned URL covers them."""
    for path in FRONTEND_DIR.glob("*.js"):
        source = path.read_text(encoding="utf-8")
        for module in re.findall(r'(?:from|import) "(\./[^"]+)"', source):
            assert (FRONTEND_DIR / module).is_file(), f"{path.name} imports {module}"
        assert not re.search(r'(?:from|import) "(?!\./)', source), f"{path.name}: external import"
    assert (FRONTEND_DIR / CARD_MODULE).is_file()


def test_card_files_stay_within_the_size_budget() -> None:
    size = sum(path.stat().st_size for path in FRONTEND_DIR.glob("*.js"))
    assert size <= SIZE_BUDGET_BYTES


def test_frontend_is_ordered_but_not_required() -> None:
    """Some installs and test harnesses run without the frontend (#329)."""
    manifest = json.loads((FRONTEND_DIR.parent / "manifest.json").read_text(encoding="utf-8"))
    assert "frontend" in manifest["after_dependencies"]
    assert "frontend" not in manifest["dependencies"]
