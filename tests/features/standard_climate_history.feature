Feature: IHP learns from a thermostat that keeps its heating mode in its state
  As a household whose thermostat is not a Versatile Thermostat
  I want IHP to find the preheats in its history
  So that it learns how fast my rooms heat instead of keeping the default values

  Background:
    Given a standard thermostat that records its heating mode as its state, without an hvac_mode attribute

  Scenario: A preheat recorded by a standard thermostat is extracted as a heating cycle
    Given its history holds a preheat from 19.0 °C to its 20.0 °C target, heating all along
    When IHP reads its history and extracts the heating cycles
    Then a single heating cycle is extracted, from 19.0 °C

  Scenario: A standard thermostat switched off is not read as heating
    Given its history holds a room at 19.0 °C below its 20.0 °C target, with the thermostat off
    When IHP reads its history and extracts the heating cycles
    Then no heating cycle is extracted
