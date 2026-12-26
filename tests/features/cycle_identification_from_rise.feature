Feature: Heating rises are identified from the temperature response of the room
  As a household whose room sensor sometimes reports an odd reading
  I want IHP to find when my room started warming and how fast from the whole rise
  So that one noisy reading or a coarse sensor no longer drops a preheat from learning

  The identification is a cycle detection mode the card compares with the current one on any
  period of the recorder; learning keeps the current mode for now (#351).

  Scenario: A morning preheat with one noisy reading is learned from
    Given the living room of 2026-11-28, at 19.0 °C with its thermostat at 18.0 °C
    And the target steps up to 20.0 °C at 05:28
    And a single 19.2 °C reading at 05:31:41, back to 19.0 °C forty seconds later
    And the room stays at 19.0 °C until 06:29, then warms by 0.33 °C per hour
    When IHP identifies the heating rises
    Then there is 1 rise, anchored at 05:28 on a setpoint step up
    And the rise has a dead time of 61 minutes, within 5 minutes
    And the rise has a heating slope of 0.33 °C/h, within 0.03 °C/h
    And the rise ends when the room reaches its target
    And the rise is learnable
    But the current extraction does not learn from that morning

  Scenario: A short load shedding during a preheat does not lose the preheat
    Given the living room of 2026-11-28, at 19.0 °C with its thermostat at 18.0 °C
    And the target steps up to 20.0 °C at 05:28
    And the thermostat sheds its load for 12 minutes at 07:00, the room not warming meanwhile
    And the room stays at 19.0 °C until 06:29, then warms by 0.33 °C per hour
    When IHP identifies the heating rises
    Then there is 1 rise, anchored at 05:28 on a setpoint step up
    And the rise has a heating slope of 0.33 °C/h, within 0.03 °C/h
    And the rise is learnable

  Scenario: A preheat switched off again and again by a central load shedding is one rise
    Given the living room of 2026-11-28, at 19.0 °C with its thermostat at 18.0 °C
    And the target steps up to 20.0 °C at 05:28
    And a central load shedding switches the heating off for 5 minutes every 10 minutes from 06:40 to 07:40
    And the room stays at 19.0 °C until 06:29, then warms by 0.33 °C per hour
    When IHP identifies the heating rises
    Then there is 1 rise, anchored at 05:28 on a setpoint step up
    And the rise ends when the room reaches its target
    And the rise has a heating slope of 0.33 °C/h, within 0.03 °C/h
    And the rise is learnable

  Scenario: A scheduler lowering the target for a few seconds does not split the preheat
    Given the living room of 2026-11-28, at 19.0 °C with its thermostat at 18.0 °C
    And the target steps up to 20.0 °C at 05:28
    And the scheduler lowers the target to 18.0 °C at 07:30 and raises it back 35 seconds later
    And the room stays at 19.0 °C until 06:29, then warms by 0.33 °C per hour
    When IHP identifies the heating rises
    Then there is 1 rise, anchored at 05:28 on a setpoint step up
    And the rise ends when the room reaches its target
    And the rise is learnable

  Scenario: A comfort slot applied during a load shedding anchors the rise when it is lifted
    Given the living room of 2026-11-28, at 19.0 °C with its thermostat at 18.0 °C
    And the thermostat sheds its load from 05:27, until the target steps up to 20.0 °C at 05:28
    And the room stays at 19.0 °C until 06:29, then warms by 0.33 °C per hour
    When IHP identifies the heating rises
    Then there is 1 rise, anchored at 05:28 on a setpoint step up
    And the rise ends when the room reaches its target
    And the rise is learnable

  Scenario: A rise with no heating demand is not a cycle
    Given a room at 20.0 °C whose thermostat targets 20.0 °C and stays idle
    And the sun warms the room by 1.5 °C over 3 hours from 11:00
    When IHP identifies the heating rises
    Then there is no rise

  Scenario: Heating restarts after a window is closed
    Given a room at 20.0 °C whose thermostat targets 20.0 °C and stays idle
    And a window is opened at 10:00 and the thermostat switches off
    And the room cools to 18.5 °C by 10:40, when the window is closed and the thermostat heats again
    And the room warms by 1.0 °C per hour from 10:55
    When IHP identifies the heating rises
    Then there is 1 rise, anchored at 10:40 on the heating mode back on
    And the rise ends when the room reaches its target
    And the rise is learnable

  Scenario: The card compares the detection modes on the day it shows
    Given the living room of 2026-11-28, at 19.0 °C with its thermostat at 18.0 °C
    And the target steps up to 20.0 °C at 05:28
    And a single 19.2 °C reading at 05:31:41, back to 19.0 °C forty seconds later
    And the room stays at 19.0 °C until 06:29, then warms by 0.33 °C per hour
    When the card compares the cycle detection modes on that day, listing the rise fit
    Then the rise fit detects 1 cycle, which learning would use
    And the thresholds detect 1 cycle, which learning would not use
    And the listed cycle has a heating slope of 0.33 °C/h, within 0.03 °C/h
    And IHP learns from the rise fit

  Scenario: A device whose administrator never chose a mode learns from the rise fit
    Given the living room of 2026-11-28, at 19.0 °C with its thermostat at 18.0 °C
    And the target steps up to 20.0 °C at 05:28
    And a single 19.2 °C reading at 05:31:41, back to 19.0 °C forty seconds later
    And the room stays at 19.0 °C until 06:29, then warms by 0.33 °C per hour
    When a device with no chosen mode learns from that day
    Then IHP learns again from that day, with 1 cycle it uses
    And the learned cycle has a heating slope of 0.33 °C/h, within 0.03 °C/h

  Scenario: A device that chose the thresholds keeps them
    Given a device whose administrator chose the thresholds
    When the device restarts
    Then IHP learns from the thresholds

  Scenario: An administrator chooses to learn from the rise fit
    Given the living room of 2026-11-28, at 19.0 °C with its thermostat at 18.0 °C
    And the target steps up to 20.0 °C at 05:28
    And a single 19.2 °C reading at 05:31:41, back to 19.0 °C forty seconds later
    And the room stays at 19.0 °C until 06:29, then warms by 0.33 °C per hour
    When an administrator chooses to learn from the rise fit after choosing the thresholds
    Then IHP learns again from that day, with 1 cycle it uses
    And the learned cycle has a heating slope of 0.33 °C/h, within 0.03 °C/h
    And IHP still learns from the rise fit after a restart

  Scenario: A shower during a preheat stands out of the other preheats of the room
    Given a bathroom preheated on 9 mornings at 0.6 °C per hour, with a shower during the last one
    When IHP detects its cycles from the rise fit
    Then the last cycle is left out because it warmed abnormally fast
    And the 8 other cycles are learned from
