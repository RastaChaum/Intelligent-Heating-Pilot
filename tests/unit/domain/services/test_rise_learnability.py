"""Unit tests for the verdict of an identified rise (#351)."""

from __future__ import annotations

from custom_components.intelligent_heating_pilot.domain.services.rise_learnability import (
    fit_verdict,
    flag_implausible_slopes,
    reference_slope,
)
from custom_components.intelligent_heating_pilot.domain.value_objects.heating_rise import (
    RiseVerdict,
)
from tests.unit.domain.fixtures import make_heating_rise, make_rise_fit


class TestFitVerdict:
    def test_a_good_fit_is_learnable(self) -> None:
        assert fit_verdict(make_rise_fit(), readings=12) is RiseVerdict.LEARNABLE

    def test_no_fit_is_not_identifiable(self) -> None:
        assert fit_verdict(None, readings=12) is RiseVerdict.NOT_IDENTIFIABLE

    def test_too_few_readings_are_not_identifiable(self) -> None:
        assert fit_verdict(make_rise_fit(), readings=2) is RiseVerdict.NOT_IDENTIFIABLE

    def test_residuals_above_sensor_noise_are_not_identifiable(self) -> None:
        assert fit_verdict(make_rise_fit(rmse=0.3), readings=12) is RiseVerdict.NOT_IDENTIFIABLE

    def test_a_model_explaining_little_is_not_identifiable(self) -> None:
        verdict = fit_verdict(make_rise_fit(r_squared=0.2), readings=12)

        assert verdict is RiseVerdict.NOT_IDENTIFIABLE

    def test_a_rise_smaller_than_two_sensor_steps_is_not_identifiable(self) -> None:
        """A noise-only segment: a slope over 10 minutes gains 0.05 °C."""
        fit = make_rise_fit(dead_time_minutes=110.0, slope_per_hour=0.3)

        assert fit_verdict(fit, readings=12) is RiseVerdict.NOT_IDENTIFIABLE


class TestReferenceSlope:
    def test_is_the_median_of_the_learnable_slopes(self) -> None:
        rises = [
            make_heating_rise(fit=make_rise_fit(slope_per_hour=slope)) for slope in (0.5, 0.7, 2.0)
        ]

        assert reference_slope(rises) == 0.7

    def test_needs_enough_learnable_rises(self) -> None:
        rises = [
            make_heating_rise(),
            make_heating_rise(),
            make_heating_rise(verdict=RiseVerdict.NOT_IDENTIFIABLE),
        ]

        assert reference_slope(rises) is None


class TestFlagImplausibleSlopes:
    def test_a_slope_far_above_the_reference_is_implausible(self) -> None:
        rise = make_heating_rise(fit=make_rise_fit(slope_per_hour=2.0))

        [flagged] = flag_implausible_slopes([rise], reference=0.5)

        assert flagged.verdict is RiseVerdict.IMPLAUSIBLE_SLOPE

    def test_a_slope_within_the_ratio_stays_learnable(self) -> None:
        rise = make_heating_rise(fit=make_rise_fit(slope_per_hour=1.5))

        assert flag_implausible_slopes([rise], reference=0.5) == [rise]

    def test_a_rise_not_learnable_keeps_its_reason(self) -> None:
        rise = make_heating_rise(
            fit=make_rise_fit(slope_per_hour=5.0), verdict=RiseVerdict.DISTURBED
        )

        assert flag_implausible_slopes([rise], reference=0.5) == [rise]

    def test_without_a_reference_nothing_is_flagged(self) -> None:
        rise = make_heating_rise(fit=make_rise_fit(slope_per_hour=5.0))

        assert flag_implausible_slopes([rise], reference=None) == [rise]
        assert flag_implausible_slopes([rise], reference=0.0) == [rise]
