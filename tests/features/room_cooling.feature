Feature: IHP learns how fast each room cools once its heater stops
  As a household that lowers its heating at night
  I want IHP to learn how many degrees each room loses without heating
  So that it can later stop the heating early without me feeling it

  Background:
    Given it is 5 °C outside and the room is at 20 °C when its heating stops at 22:00

  Scenario: A room learns its cooling from its nights
    Given 3 nights without heating for 4 hours
    When IHP reads the history
    Then the room can predict its temperature up to 4 hours after a stop
    And the temperature it loses in the first hour is shown

  Scenario: A room without enough nights says that it is learning
    Given 2 nights without heating for 4 hours
    When IHP reads the history
    Then the temperature lost is unknown
    And its status is "learning"

  Scenario: A climate that does not say when it heats still learns its cooling
    Given a standard climate that does not say when it heats
    And 3 nights where its setpoint is lowered from 20 to 16 °C for 4 hours
    When IHP reads the history
    Then the temperature it loses in the first hour is shown

  Scenario: An open window ends the period whatever the thermostat does about it
    Given 1 night without heating for 4 hours
    And its window opened at 23:30
    When IHP reads the history
    Then the room was followed until 23:30

  Scenario: Predict how long a room stays above a floor
    Given a room that loses its heat in a straight line, with a speed of 20 hours
    When I ask how long it takes to cool to 19 °C
    Then the answer is 83 minutes

  Scenario: Reset the learned cooling
    Given 3 nights without heating for 4 hours
    And IHP has read the history
    When the user resets its learning
    Then the temperature lost is unknown
    When IHP reads the history
    Then the temperature it loses in the first hour is shown
