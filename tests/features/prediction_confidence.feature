Feature: Prediction confidence from the arrival of driven preheats
  As a user who lets IHP preheat my rooms
  I want the prediction confidence to say how often my room reached its target on time
  So that I can tell whether IHP has learned my room

  Background:
    Given IHP drives the preheat of a slot at 07:00 with a target of 20.0 °C at a slope of 1.0 °C/h

  Scenario: Nothing measured yet gives no percentage
    Then the prediction confidence is unknown
    And 0 measured preheats are reported

  Scenario: The room arrives before the slot
    When the room temperature is 19.0 °C at 06:00
    And the room temperature is 20.0 °C at 06:50
    And the slot time passes
    Then a preheat arriving 10 minutes early is recorded
    And the prediction confidence is 19 percent

  Scenario: The room arrives when its sensor first reads the target
    # The sensor holds 19.8 °C until it reports 20.0 °C: no arrival time is invented in between
    When the room temperature is 19.8 °C at 06:00
    And the room temperature is 20.0 °C at 06:54
    And the slot time passes
    Then a preheat arriving 6 minutes early is recorded

  Scenario: A room still short of its target is watched after its slot
    When the room temperature is 19.0 °C at 06:00
    And the slot time passes with the room at 19.4 °C
    And the room temperature is 19.9 °C at 07:25
    Then a preheat arriving 25 minutes late is recorded

  Scenario: A user change during the preheat is left out
    When the room temperature is 19.0 °C at 06:00
    And a user changes the thermostat at 06:20
    And the room temperature is 20.0 °C at 06:50
    And the slot time passes
    Then the preheat is recorded as left out because of a user change
    And the prediction confidence is unknown

  Scenario: A preheat cancelled before its slot records nothing
    When the room temperature is 19.0 °C at 06:00
    And the slot is removed at 06:30
    And the slot time passes
    Then no preheat is recorded

  Scenario: Four close arrivals and a late one
    # Each arrival scores on a bell: 50 % at 24 min late or 37.5 min early (comfort first)
    Given five measured preheats of the last days with errors of -5, 3, 10, -12 and 40 minutes
    Then the prediction confidence is about 79 percent
    And the median arrival error is 3 minutes
