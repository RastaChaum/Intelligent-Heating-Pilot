Feature: Regulation pulses are told apart from preheats
  As a household whose TPI thermostat holds the room a few tenths below its target
  I want its maintenance pulses named as such, and counted apart
  So that the cycle list shows the preheats IHP learns from, not the pulses that keep the room warm

  Background:
    Given a room heated to 20.0 °C

  Scenario: A pulse just below the target is a regulation cycle
    Given a cycle on day 1 from 19.76 °C to 19.7 °C in which the room never gained 0.2 °C
    When the user reads the cycles
    Then the cycle of day 1 is reported as "regulation"
    And the cycle of day 1 is not learned from

  Scenario: A cycle far below the target that never warmed the room is not a regulation cycle
    Given a cycle on day 1 from 19.0 °C to 19.1 °C in which the room never gained 0.2 °C
    When the user reads the cycles
    Then the cycle of day 1 is reported as "no_heating_phase"

  Scenario: A short preheat just below the target is learned from
    Given a cycle on day 1 from 19.6 °C to 20.0 °C whose room warmed after its dead time
    When the user reads the cycles
    Then the cycle of day 1 is reported as "used"

  Scenario: Regulation cycles do not change what IHP learns
    Given a cycle on day 1 from 18.0 °C to 20.0 °C whose room warmed after its dead time
    And a cycle on day 2 from 19.76 °C to 19.7 °C in which the room never gained 0.2 °C
    When IHP learns from the stored cycles
    Then the global slope is the one of the cycle of day 1

  Scenario: The cycle list counts the regulation cycles apart
    Given a cycle on day 1 from 18.0 °C to 20.0 °C whose room warmed after its dead time
    And a cycle on day 2 from 19.76 °C to 19.7 °C in which the room never gained 0.2 °C
    And a cycle on day 3 from 19.75 °C to 19.75 °C in which the room never gained 0.2 °C
    When a dashboard reads the cycle list
    Then the summary counts 3 cycles, 1 used and 2 regulation cycles
