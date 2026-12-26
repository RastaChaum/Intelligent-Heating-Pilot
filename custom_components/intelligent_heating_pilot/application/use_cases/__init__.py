"""Use cases for Intelligent Heating Pilot.

This package contains use cases that encapsulate single business operations.
Each use case is a focused, testable unit of business logic.

Use cases follow the Single Responsibility Principle and are composed by
the HeatingOrchestrator to implement complex workflows.
"""

from __future__ import annotations

from .calculate_anticipation_use_case import CalculateAnticipationUseCase
from .choose_learning_mode_use_case import ChooseLearningModeUseCase
from .compare_cycle_detection_use_case import (
    CompareCycleDetectionUseCase,
    DetectionComparison,
    DetectionSummary,
)
from .control_preheating_use_case import ControlPreheatingUseCase
from .learn_cooling_use_case import LearnCoolingUseCase
from .learning_insights_use_case import (
    CycleInsight,
    CyclesInsight,
    HourSlopeInsight,
    LearningInsightsUseCase,
    SlopesInsight,
)
from .manage_cycle_exclusions_use_case import ManageCycleExclusionsUseCase
from .schedule_anticipation_action_use_case import ScheduleAnticipationActionUseCase
from .track_preheat_arrival_use_case import TrackPreheatArrivalUseCase
from .update_cache_data_use_case import LearningResetError, UpdateCacheDataUseCase

__all__ = [
    "CalculateAnticipationUseCase",
    "ChooseLearningModeUseCase",
    "CompareCycleDetectionUseCase",
    "DetectionComparison",
    "DetectionSummary",
    "ControlPreheatingUseCase",
    "CycleInsight",
    "CyclesInsight",
    "HourSlopeInsight",
    "LearnCoolingUseCase",
    "LearningInsightsUseCase",
    "ManageCycleExclusionsUseCase",
    "SlopesInsight",
    "LearningResetError",
    "ScheduleAnticipationActionUseCase",
    "TrackPreheatArrivalUseCase",
    "UpdateCacheDataUseCase",
]
