"""Unit tests for prediction confidence sensor normalization."""

from __future__ import annotations

from unittest.mock import Mock

import pytest

from custom_components.intelligent_heating_pilot.sensor import (
    IntelligentHeatingPilotPredictionConfidenceSensor,
)


@pytest.fixture
def mock_config_entry() -> Mock:
    """Create a mock config entry."""
    config_entry = Mock()
    config_entry.entry_id = "test_entry_123"
    config_entry.data = {"name": "Test IHP"}
    return config_entry


@pytest.fixture
def mock_coordinator() -> Mock:
    """Create a mock coordinator for testing."""
    return Mock()


@pytest.fixture
def confidence_sensor(
    mock_coordinator: Mock,
    mock_config_entry: Mock,
) -> IntelligentHeatingPilotPredictionConfidenceSensor:
    """Create prediction confidence sensor instance."""
    return IntelligentHeatingPilotPredictionConfidenceSensor(
        coordinator=mock_coordinator,
        config_entry=mock_config_entry,
        name="Test IHP",
    )


class TestPredictionConfidenceSensor:
    """Regression tests for confidence scaling."""

    def test_confidence_from_ratio(
        self, confidence_sensor: IntelligentHeatingPilotPredictionConfidenceSensor
    ) -> None:
        """Ensure 0-1 confidence is displayed as 0-100%."""
        confidence_sensor._handle_anticipation_result({"confidence_level": 0.85})
        assert confidence_sensor.native_value == 85.0

    def test_confidence_from_percent(
        self, confidence_sensor: IntelligentHeatingPilotPredictionConfidenceSensor
    ) -> None:
        """Ensure 0-100 confidence is not double-scaled."""
        confidence_sensor._handle_anticipation_result({"confidence_level": 85.0})
        assert confidence_sensor.native_value == 85.0

    def test_none_confidence_resets_state(
        self, confidence_sensor: IntelligentHeatingPilotPredictionConfidenceSensor
    ) -> None:
        """Ensure None confidence_level resets sensor state."""
        confidence_sensor._handle_anticipation_result({"confidence_level": 0.5})
        assert confidence_sensor.native_value == 50.0

        confidence_sensor._handle_anticipation_result({"confidence_level": None})
        assert confidence_sensor.native_value is None

    def test_arrival_statistics_become_attributes(
        self, confidence_sensor: IntelligentHeatingPilotPredictionConfidenceSensor
    ) -> None:
        """The arrival errors of measured preheats are shown with the confidence (#301)."""
        statistics = {
            "preheats_count": 5,
            "within_tolerance_count": 4,
            "median_error_minutes": 3.0,
            "mean_error_minutes": 7.2,
            "mean_absolute_error_minutes": 14.0,
            "last_error_minutes": -5.0,
            "tolerance_minutes": 15.0,
        }

        confidence_sensor._handle_anticipation_result(
            {"confidence_level": 0.8, "prediction_confidence": statistics}
        )

        attributes = confidence_sensor.extra_state_attributes
        assert confidence_sensor.native_value == 80.0
        assert {k: attributes[k] for k in statistics} == statistics
        assert "environmental_data_available" not in attributes

    def test_nothing_measured_is_unknown_with_a_zero_count(
        self, confidence_sensor: IntelligentHeatingPilotPredictionConfidenceSensor
    ) -> None:
        """Without a measured preheat the state is unknown, whatever the slope (#301)."""
        confidence_sensor._handle_anticipation_result(
            {
                "confidence_level": None,
                "learned_heating_slope": 2.0,
                "prediction_confidence": {"preheats_count": 0},
            }
        )

        assert confidence_sensor.native_value is None
        assert confidence_sensor.extra_state_attributes["preheats_count"] == 0
