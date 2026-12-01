"""Tell the heating cycles stored in an older format, and what they miss (#329).

IHP 0.7.1 started recording, with each cycle, whether the thermostat reported a
disturbance and whether the room warmed up (#255), the temperature at the end of the dead
time (#245), the slot a late preheat was heating for (#254) and the plateau that ends the
heating phase (#267). They shipped together, so a stored cycle without a disturbance or
heating-phase value was stored before 0.7.1 and misses all of them.

The values are the only evidence: every save rewrites all stored cycles with every key, so
the stored file does not tell when a cycle was first written. A cycle stored in the current
format may still have no plateau or slot, simply because it had none.

Cycles stored before 0.7.1 are re-extracted in the current format only after a learning
reset, and only within the recorder's retention: IHP keeps the older ones as they are.
"""

from __future__ import annotations

from ..value_objects import HeatingCycle

# Information first recorded with each cycle in IHP 0.7.1, named after the stored fields.
INFORMATION_RECORDED_SINCE_0_7_1: tuple[str, ...] = (
    "disturbed",
    "heating_phase_observed",
    "dead_time_end_temp",
    "scheduled_slot_time",
    "plateau",
)


def is_outdated_cycle_record(cycle: HeatingCycle) -> bool:
    """Tell whether a cycle was stored in a format older than the current one.

    Args:
        cycle: A stored heating cycle.

    Returns:
        True if the cycle was stored before IHP recorded its learning status (0.7.1).
    """
    return not cycle.has_learning_status


def missing_cycle_information(cycle: HeatingCycle) -> tuple[str, ...]:
    """List the information a cycle misses because of the format it was stored in.

    Args:
        cycle: A stored heating cycle.

    Returns:
        The names of INFORMATION_RECORDED_SINCE_0_7_1 the cycle could not record, in that
        order; empty for a cycle stored in the current format.
    """
    if not is_outdated_cycle_record(cycle):
        return ()
    recorded = {
        "disturbed": cycle.disturbed is not None,
        "heating_phase_observed": cycle.heating_phase_observed is not None,
        "dead_time_end_temp": cycle.dead_time_end_temp is not None,
        "scheduled_slot_time": cycle.scheduled_slot_time is not None,
        "plateau": cycle.plateau_start_time is not None,
    }
    return tuple(name for name in INFORMATION_RECORDED_SINCE_0_7_1 if not recorded[name])
