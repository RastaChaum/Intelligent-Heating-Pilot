"""What relearning from the recorder history forgets first (#352)."""

from __future__ import annotations

from enum import Enum


class RelearnScope(Enum):
    """How much a device forgets before it reads the recorder history again.

    Relearning is one operation: forget, read every day still in the recorder, learn. Only
    what is forgotten differs. The cycles older than the recorder history exist nowhere
    else, so forgetting them is final.
    """

    # The days read: stored cycles are kept until their own history is read again
    HISTORY = "history"
    # The cycles and what was learned from them, not the measured preheat arrivals (#351)
    CYCLES = "cycles"
    # Everything learned, measured preheat arrivals included
    EVERYTHING = "everything"
