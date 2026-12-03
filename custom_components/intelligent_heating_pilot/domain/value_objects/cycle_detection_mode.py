"""How heating cycles are detected in a climate history (#351)."""

from __future__ import annotations

from enum import Enum


class CycleDetectionMode(Enum):
    """A pluggable way of detecting heating cycles, compared from the card.

    Each mode is an implementation of ``IHeatingCycleService``. IHP learns from one of them;
    the others can be run on any period of the recorder to compare what they detect.
    """

    # Control signals delimit the cycle, thresholds measure it (HeatingCycleService)
    THRESHOLDS = "thresholds"
    # A demand anchors a rise, a fit of the whole rise measures it (RiseCycleExtractionService)
    RISE_FIT = "rise_fit"


# The mode a device learns from until its user chooses another one (#351)
DEFAULT_LEARNING_DETECTION_MODE = CycleDetectionMode.THRESHOLDS
