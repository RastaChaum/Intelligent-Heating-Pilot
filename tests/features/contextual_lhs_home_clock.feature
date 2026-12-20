Feature: A slot reads the slope learned at its hour on the home's clock
  As a user whose home is not on UTC
  I want each scheduled slot to read the slope learned at its own local hour
  So that the anticipation uses how the room heats at that time of day, whatever my scheduler

  The learning files each cycle under an hour of the home's clock. Schedulers publish slot
  times in several forms: ha-chauffage's "Next change" is a timestamp sensor, which Home
  Assistant always states in UTC.

  Background:
    Given the home is in the "Europe/Paris" time zone
    And a heating slope learner on the home's clock
    And the global heating slope is 0.4 degrees per hour
    And a preheat that reached its target at 15:25 home time, heating at 2.0 degrees per hour
    And contextual slopes are learned from these cycles

  Scenario Outline: A ha-chauffage slot stated in UTC reads the slope of its local hour
    Given the ha-chauffage next change is "<next_change>"
    When the heating slope for the next change is requested
    Then the next change is looked up under 15:00
    And the heating slope returned is 2.0 degrees per hour

    Examples:
      | season | next_change               |
      | winter | 2026-12-16T14:30:00+00:00 |
      | summer | 2026-07-16T13:30:00+00:00 |
