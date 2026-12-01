Feature: Exclude heating cycles from learning, one by one or all those stored in an older format
  As a user who sees a preheat start too early or too late
  I want to exclude the cycles that do not show how my room heats, and the ones stored in an older format
  So that IHP learns only from the cycles I trust

  Background:
    Given a room whose cycles are stored for 30 days

  Scenario: An excluded cycle no longer counts in the learned slopes
    Given a morning cycle on day 1 that heated at 1.0 °C per hour
    And a morning cycle on day 2 that heated at 3.0 °C per hour
    And IHP learned from the stored cycles
    When the user excludes the cycle of day 2
    Then the global slope is 1.0 °C per hour
    And the cycle of day 2 is reported as "excluded"
    And the sensors are refreshed

  Scenario: An exclusion survives a re-extraction of the cycles
    Given a morning cycle on day 1 that heated at 1.0 °C per hour
    And a morning cycle on day 2 that heated at 3.0 °C per hour
    And the user excluded the cycle of day 2
    When the cycles are extracted again from the history
    Then the global slope is 1.0 °C per hour
    And the cycle of day 2 is reported as "excluded"

  Scenario: A cycle learned from again counts again
    Given a morning cycle on day 1 that heated at 1.0 °C per hour
    And a morning cycle on day 2 that heated at 3.0 °C per hour
    And the user excluded the cycle of day 2
    When the user learns from the cycle of day 2 again
    Then the global slope is 2.0 °C per hour
    And the cycle of day 2 is reported as "used"

  Scenario: The hour of an excluded cycle falls back to the global slope
    Given a morning cycle on day 1 that heated at 1.0 °C per hour
    And an evening cycle on day 1 that heated at 3.0 °C per hour
    And IHP learned from the stored cycles
    When the user excludes the evening cycle of day 1
    Then the evening hour is rejected and has no learned slope

  Scenario: Cycles stored in an older format are flagged with what they miss
    Given a morning cycle on day 1 stored before 0.7.1 that heated at 3.0 °C per hour
    And a morning cycle on day 2 that heated at 1.0 °C per hour
    When the user reads the cycles
    Then only the cycle of day 1 is flagged as stored in an older format
    And the cycle of day 1 misses the disturbance, the heating phase, the dead time end temperature, the late preheat slot and the plateau

  Scenario: All cycles stored in an older format are excluded at once
    Given a morning cycle on day 1 stored before 0.7.1 that heated at 3.0 °C per hour
    And a morning cycle on day 2 stored before 0.7.1 that heated at 3.0 °C per hour
    And a morning cycle on day 3 that heated at 1.0 °C per hour
    And IHP learned from the stored cycles
    When the user excludes the cycles stored in an older format
    Then 2 cycles are excluded
    And the global slope is 1.0 °C per hour

  Scenario: A cycle excluded for its older format is learned again once stored in the current format
    Given a morning cycle on day 1 stored before 0.7.1 that heated at 3.0 °C per hour
    And a morning cycle on day 2 that heated at 1.0 °C per hour
    And the user excluded the cycles stored in an older format
    When the cycle of day 1 is stored again in the current format
    Then the global slope is 2.0 °C per hour
    And the cycle of day 1 is reported as "used"

  Scenario: Excluding every cycle brings back the configured dead time
    Given a morning cycle on day 1 that heated at 1.0 °C per hour after a 25 minute dead time
    And IHP learned from the stored cycles
    When the user excludes the cycle of day 1
    Then no dead time is learned, so the configured dead time applies

  Scenario: Exclusions of cycles older than the retention are forgotten
    Given the user excluded a cycle 31 days ago and a cycle 29 days ago
    When IHP refreshes its cycles
    Then only the exclusion of the cycle 29 days ago is kept

