"""Shared rule deciding which heating cycles are learned from, and which learned slopes are used.

The global LHS, the contextual LHS and the dead time all use this rule, so a cycle
rejected by one is never averaged by another (#223, #245).

A cycle is excluded because the user excluded it (#329), because the thermostat reported a
disturbance (load shedding, safety mode) or because it never warmed the room, not because it
heated slowly: a speed floor cannot tell a disturbed cycle from a genuinely slow heating
system such as underfloor heating, and it dropped the slowest preheats, the very ones that
teach IHP to start earlier (#255).

A cycle that never warmed the room is a regulation pulse when it started just below its
target: it is not learned from either, and the card hides it by default (#345).
"""

from __future__ import annotations

from enum import Enum

from ..constants import (
    LEGACY_MINIMUM_REALISTIC_LHS,
    REGULATION_MAX_START_GAP_C,
    TEMP_FLOAT_TOLERANCE_C,
)
from ..value_objects import HeatingCycle
from ..value_objects.heating_rise import RiseVerdict


class CycleLearningVerdict(Enum):
    """Whether a cycle is learned from, and if not, why (#329).

    Exposed to the user, so each value names one cause the user can act on or understand.
    """

    USED = "used"
    EXCLUDED = "excluded"
    DISTURBED = "disturbed"
    REGULATION = "regulation"
    NO_HEATING_PHASE = "no_heating_phase"
    NO_HEATING_SLOPE = "no_heating_slope"
    LEGACY_TOO_SLOW = "legacy_too_slow"
    NOT_IDENTIFIABLE = "not_identifiable"
    IMPLAUSIBLE_SLOPE = "implausible_slope"
    ABNORMAL_WARMING = "abnormal_warming"


# Verdict of a cycle detected from the temperature response, by the verdict of its rise (#351)
_RISE_VERDICTS = {
    RiseVerdict.LEARNABLE: CycleLearningVerdict.USED,
    RiseVerdict.DISTURBED: CycleLearningVerdict.DISTURBED,
    RiseVerdict.NOT_IDENTIFIABLE: CycleLearningVerdict.NOT_IDENTIFIABLE,
    RiseVerdict.IMPLAUSIBLE_SLOPE: CycleLearningVerdict.IMPLAUSIBLE_SLOPE,
}


def is_regulation_cycle(cycle: HeatingCycle) -> bool:
    """Tell whether a cycle is a regulation pulse rather than a preheat (#345).

    A TPI thermostat holding the room a few tenths below its target heats in short pulses.
    A pulse while the room is just past the start threshold starts a cycle that has nothing
    to preheat and ends before the room gains enough to end its dead time. A cycle whose
    heating phase was observed is never one, so no learnable cycle is ever hidden. A cycle
    cached before the heating phase was recorded is not one either: nothing tells it apart.

    Args:
        cycle: The heating cycle to check.

    Returns:
        True if no heating phase was observed and the room started less than
        REGULATION_MAX_START_GAP_C below its target.
    """
    start_gap = cycle.target_temp - cycle.start_temp
    return (
        cycle.heating_phase_observed is False
        and start_gap < REGULATION_MAX_START_GAP_C - TEMP_FLOAT_TOLERANCE_C
    )


def learning_verdict(cycle: HeatingCycle) -> CycleLearningVerdict:
    """Tell whether a cycle can be learned from, and if not, why.

    The user's exclusion comes first: it is the one decision the user made. A cycle cached
    before its disturbance was recorded keeps the former speed floor: some of those cycles
    were disturbed by safety mode (#223), and nothing else tells them apart. A regulation
    pulse is named before the missing heating phase it shares with other cycles, so the
    card can hide it (#345); a disturbance stays the more important reason. A cycle detected
    from the temperature response carries the verdict of its rise (#351), unless it warmed
    far faster than the other cycles of the room (#310): that also names why a rise bent by a
    shower is not identifiable. A cycle the user keeps is learned from whatever IHP makes of
    it, as long as it has a slope to learn.

    Args:
        cycle: The heating cycle to check.

    Returns:
        USED if the cycle is learned from, else the first reason it is not.
    """
    if cycle.excluded:
        return CycleLearningVerdict.EXCLUDED
    if cycle.kept and cycle.avg_heating_slope > 0:
        return CycleLearningVerdict.USED
    return automatic_verdict(cycle)


def automatic_verdict(cycle: HeatingCycle) -> CycleLearningVerdict:
    """What IHP makes of a cycle, whatever the user decided about it.

    Args:
        cycle: The heating cycle to check.

    Returns:
        USED if IHP would learn from the cycle by itself, else the first reason it would not.
    """
    if cycle.identification_verdict is not None:
        verdict = _RISE_VERDICTS[cycle.identification_verdict]
        if cycle.abnormal_warming and verdict is not CycleLearningVerdict.DISTURBED:
            return CycleLearningVerdict.ABNORMAL_WARMING
        return verdict
    if not cycle.has_learning_status:
        if cycle.avg_heating_slope >= LEGACY_MINIMUM_REALISTIC_LHS:
            return CycleLearningVerdict.USED
        return CycleLearningVerdict.LEGACY_TOO_SLOW
    if cycle.disturbed is not False:
        return CycleLearningVerdict.DISTURBED
    if is_regulation_cycle(cycle):
        return CycleLearningVerdict.REGULATION
    if cycle.heating_phase_observed is not True:
        return CycleLearningVerdict.NO_HEATING_PHASE
    if cycle.avg_heating_slope <= 0:
        return CycleLearningVerdict.NO_HEATING_SLOPE
    return CycleLearningVerdict.USED


def can_be_included(cycle: HeatingCycle) -> bool:
    """Whether the user can have a cycle that is left out learned from.

    Any cycle with a positive slope: without one there is nothing to learn, and averaging it
    would only distort the room's slope.
    """
    return cycle.avg_heating_slope > 0 and not is_learnable_cycle(cycle)


def is_learnable_cycle(cycle: HeatingCycle) -> bool:
    """Tell whether a cycle can be learned from.

    Args:
        cycle: The heating cycle to check.

    Returns:
        True if the user did not exclude the cycle and, for a cycle with a learning status,
        it was not disturbed, warmed the room and heated after its dead time; for a cycle
        without one, if its slope is at least LEGACY_MINIMUM_REALISTIC_LHS.
    """
    return learning_verdict(cycle) is CycleLearningVerdict.USED


def filter_learnable_cycles(cycles: list[HeatingCycle]) -> list[HeatingCycle]:
    """Keep only the cycles that can be learned from.

    Args:
        cycles: Heating cycles to filter.

    Returns:
        The learnable cycles, in their original order.
    """
    return [cycle for cycle in cycles if is_learnable_cycle(cycle)]


def is_usable_lhs(lhs: float | None) -> bool:
    """Tell whether a learned heating slope can drive an anticipation.

    Any positive slope is usable, however slow: replacing a slow room's slope with the
    default would make its anticipation far too short (#255).

    Args:
        lhs: Learned heating slope in °C/hour, or None if none was learned.

    Returns:
        True if the slope is strictly positive.
    """
    return lhs is not None and lhs > 0
