Feature: A preheat longer than the maximum cycle duration is cut, not discarded
  As a household whose thermostat approaches its target slowly
  I want IHP to keep and learn from my slowest preheats
  So that it does not learn from the fast mornings only and start too late

  Background:
    Given a thermostat targeting 20.0 °C, read every 6 minutes by a sensor reporting 0.1 °C steps
    And heating cycles last at most 120 minutes

  Scenario: A slow preheat is cut at the maximum duration and learned from
    Given a preheat from 18.4 °C that stays flat for 30 minutes, then rises 0.4 °C per hour to its target
    When IHP extracts the heating cycles
    Then a single cycle is extracted, lasting 120 minutes and ending at 19.0 °C
    And the cycle has a dead time of 60 minutes
    And the cycle has a heating slope of 0.4 °C/h
    And the cycle is learned from

  Scenario: A cut preheat stays filed under the slot it was heating for
    Given a preheat from 18.4 °C that stays flat for 30 minutes, then rises 0.4 °C per hour to its target
    And its comfort slot comes due 200 minutes after the preheat started
    When IHP extracts the heating cycles
    Then a single cycle is extracted, lasting 120 minutes and ending at 19.0 °C
    And the cycle is filed under the slot due 200 minutes after the preheat started

  Scenario: A preheat within the maximum duration ends when the room reaches its target
    Given a preheat from 19.0 °C that stays flat for 12 minutes, then rises 1.0 °C per hour to its target
    When IHP extracts the heating cycles
    Then a single cycle is extracted, lasting 60 minutes and ending at 19.8 °C
    And the cycle has a heating slope of 1.0 °C/h
