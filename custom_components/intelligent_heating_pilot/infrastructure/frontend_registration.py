"""Serve the Lovelace card shipped with the integration and load it in the frontend (#329).

The card files are served under a path that holds the integration version and a fingerprint
of the card files, so an upgrade changes the URL of every module, relative imports included,
and no browser keeps an old card. The version alone is not enough: release candidates share
the version of the release they prepare, and the files are served with long cache headers,
so a browser kept the card of an earlier candidate (#351). The card module is added to every frontend page with ``add_extra_js_url``: it works
for storage and YAML dashboards alike, without registering a Lovelace resource.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from ..const import DOMAIN

_LOGGER = logging.getLogger(__name__)

FRONTEND_DIR = Path(__file__).parent.parent / "frontend"
CARD_MODULE = "ihp-card.js"
DATA_FRONTEND_REGISTERED = f"{DOMAIN}_frontend_registered"
FINGERPRINT_LENGTH = 12


def frontend_fingerprint(directory: Path) -> str:
    """Return a short digest of the names and contents of the card files.

    Any change to a card file changes it, whatever the integration version says.

    Args:
        directory: Directory holding the card files.

    Returns:
        The first ``FINGERPRINT_LENGTH`` hexadecimal characters of the digest.
    """
    digest = hashlib.sha256()
    for file in sorted(path for path in directory.iterdir() if path.is_file()):
        digest.update(file.name.encode())
        digest.update(file.read_bytes())
    return digest.hexdigest()[:FINGERPRINT_LENGTH]


def frontend_url_path(version: str, fingerprint: str) -> str:
    """Return the URL the card files are served under for a version and a fingerprint."""
    return f"/{DOMAIN}/frontend/{version}-{fingerprint}"


async def async_register_frontend(hass: HomeAssistant) -> None:
    """Serve the card files and load the card module on every frontend page.

    Does nothing when HTTP or the frontend is not set up (some test harnesses), and only
    once per Home Assistant run.

    Args:
        hass: Home Assistant instance.
    """
    if hass.data.get(DATA_FRONTEND_REGISTERED):
        return
    if getattr(hass, "http", None) is None:
        _LOGGER.debug("HTTP is not set up: the IHP card is not served")
        return

    from homeassistant.components.frontend import DATA_EXTRA_MODULE_URL, add_extra_js_url
    from homeassistant.components.http import StaticPathConfig

    integration = await async_get_integration(hass, DOMAIN)
    fingerprint = await hass.async_add_executor_job(frontend_fingerprint, FRONTEND_DIR)
    url_path = frontend_url_path(str(integration.version), fingerprint)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(url_path, str(FRONTEND_DIR), cache_headers=True)]
    )
    if DATA_EXTRA_MODULE_URL in hass.data:
        add_extra_js_url(hass, f"{url_path}/{CARD_MODULE}")
    else:
        _LOGGER.debug("The frontend is not set up: the IHP card is served but not loaded")
    hass.data[DATA_FRONTEND_REGISTERED] = True
    _LOGGER.debug("IHP card served at %s", url_path)
