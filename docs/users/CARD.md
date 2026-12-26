# The IHP Card

The **Intelligent Heating Pilot** card shows, for one IHP device, what IHP knows and why it
acts: its status, a timeline of the room, the slope it learned for each hour and every heating
cycle it learned from. From the card you can exclude a cycle that does not show how your room
heats, exclude in one action every cycle stored in an older format, and reset the learning.

The card does not change any IHP setting: they stay in **Settings › Devices & services ›
Intelligent Heating Pilot**.

![The IHP card on a desktop dashboard](images/card-desktop-en.png)

## Adding the card

The card ships with the integration: there is nothing else to install. After updating IHP,
reload the browser page (or restart the companion app) once.

1. Open a dashboard, then **Edit dashboard › Add card**.
2. Search for **Intelligent Heating Pilot** and pick it.
3. Choose the IHP device, the timeline period (on a phone and otherwise) and the sections
   to show.

![The card editor](images/card-editor-en.png)

In YAML:

```yaml
type: custom:intelligent-heating-pilot-card
entry_id: 01JD...        # the IHP device; the first one is used when omitted
days: 3                  # timeline period: 1, 3 or 7
days_narrow: 1           # timeline period on a card narrower than 640 px (a phone)
show_status: true
show_timeline: true
show_slopes: true
show_cycles: true
```

One card shows one device. Add a card per room; in a *sections* view, give the card the full
width so the cycle table has room. Narrower than about 640 px, the table becomes a list.

## Sections

### Status

The next slot and its target, the anticipated start (and how long before the slot), the
global slope, the slope learned for the next slot's hour, the prediction confidence with the
typical arrival error and the number of measured preheats, how early or late the **last
preheat** IHP drove arrived (or why it does not count), the dead time and the last cycle.
See [Confidence Levels](HOW_IT_WORKS.md#-confidence-levels). The chip next to the device name says whether IHP is **waiting**,
**preheating** (between the anticipated start and the slot) or **disabled**.

Click a tile to open the Home Assistant dialog of its sensor, with its history, as on any
entity card. The last preheat opens the prediction confidence, which measures it; the last
cycle opens that cycle.

When IHP is driving a slot itself (Climate Scheduler, ha-chauffage, native schedules with
direct control, wake-up sources), the card says which slot and what it applied.

### Timeline

The room temperature (solid line) and the setpoint (dashed), over 24 hours, 3 days or 7
days. By default the card shows the last 24 hours on a phone (any card narrower than about
640 px) and the last 3 days otherwise, with the next hours: see `days_narrow` and `days`.

- **◆ / ◇** a slot that came due / the next slot;
- an orange **bar** under the chart for each anticipation, from the anticipated start to the
  slot;
- a **band** for each detected heating cycle: green if IHP learns from it, orange if not.
  Regulation cycles have no band (see below).

Move the pointer over the chart, or touch it and slide sideways on a phone, to read the
time, the room temperature and the setpoint under it, and the cycle or anticipation there.

**‹** and **›** show the period before or after, one period at a time (one day in 24 h).
Click the date to pick the last day shown in a calendar. A period you navigate to covers
whole days; **Back to now** returns to the live period, which **Live** marks.

The full-screen button next to the title opens the chart over the whole window, with the
same controls. On a phone, turn it sideways for a wider chart.

The temperature comes from the recorder: Home Assistant keeps 10 days by default.

### Learned slope by hour

One bar per hour: the slope IHP learned from the cycles of that hour, the one it uses to plan
a slot at that hour. A cycle counts under the hour of the slot it was late for, else under the
hour nearest to its end, exactly as IHP learns it.

- A **hatched** bar is a *rejected* hour: it heated, but none of its cycles can be learned
  from (disturbed, excluded…). It uses the global slope, drawn as the dashed line.
- The hour of the next slot is highlighted.
- An hour without a bar has no cycle: it uses the global slope.

Move the pointer over an hour to read its slope and its cycles. **Click an hour** to list,
below, every cycle learned under it, whatever its date, used or not: the cycles that make
its slope, or the ones that got it rejected. Click it again, or **Period shown**, to
go back. This chart also opens full screen.

### Heating cycles

Newest first. **Period shown** lists the cycles of the period the timeline shows; **Whole
history** lists every cycle IHP keeps, whatever the timeline shows. Clicking an hour of the
slopes chart lists that hour's. For each: start, duration, start and end temperatures, target,
heating slope, dead time, outdoor temperature, and whether IHP learns from it. When it does
not, the card says why:

| Shown as | Meaning |
| --- | --- |
| Used | The cycle is averaged into its hour's slope, the global slope and the dead time. |
| Excluded by you | You excluded it from learning. |
| Disturbed | The thermostat reported load shedding or safety mode during the cycle. |
| Regulation | The room was already within 0.5 °C of its target, and did not warm up. |
| The room never warmed up | The room did not gain enough to end the dead time. |
| No heating after the dead time | The room did not warm up after the dead time. |
| Too slow for the former rule | A cycle stored in an older format, slower than 0.2 °C/h. |
| No clear rise in the temperature | *Rise fit* only: the fitted rise does not describe the readings well enough. |
| Slope far above the other cycles | *Rise fit* only: more than three times the median slope of the period. |
| Warmed abnormally fast | *Rise fit* only: at one point the room warmed far faster than in its other cycles (see below). |

A thermostat driven by TPI often holds the room a few tenths below its target with short
heating pulses. Each pulse can start a cycle that has nothing to preheat: IHP names it a
**regulation** cycle and does not learn from it, as it never warmed the room. The **All** and
**Not used** filters, the timeline and the last cycle of the status leave these cycles out;
the **Regulation (N)** filter, shown when there are some, lists them. A cycle whose room
warmed up is never a regulation cycle, however close to the target it started. Many of them
may mean your thermostat settles below its target: see its TPI settings.

A shower or an oven warms a room faster than its heater does. For each *rise fit* cycle, IHP
measures the **fastest 15 minutes** and compares them with those of the room's other cycles.
The limit is the median of the room plus 3.5 times the usual spread around it, and at least
two steps of your sensor above the median. A cycle above the limit is shown as **Warmed
abnormally fast** and is not learned from; its details give its speed and the room's limit.

- The check starts once the room has 8 cycles IHP can learn from.
- Cycles you exclude do not count in what is usual for the room. If showers happen during most
  preheats, exclude those cycles by hand so that IHP can tell them apart.
- If the cycle was a normal one, open it and choose **Include in learning**.
- Heat that comes slowly, such as the sun, is not detected.
- Cycles stored before this check have no speed: **Learn again from the history** measures them.

Open a cycle to see its temperature curve (dead time shaded, measured slope dotted, target
dashed; move the pointer over it to read the temperature), all its values and the slope of the hour it is learned under. When the recorder no
longer has the cycle, the card draws it from its stored values and says so.

![Details of a cycle](images/card-details-en.png)

### Comparing the detection modes

IHP can find heating cycles in more than one way. The **Cycles** switch above the list
chooses what it shows:

- **Learned**: the cycles IHP stored and learns from (the default).
- **Thresholds**: the cycles found live, on the period the timeline shows, with the former
  detection: the dead time ends at the first reading 0.2 °C above the start.
- **Rise fit**: the cycles found live by anchoring each rise on the start of the heating demand
  and fitting the dead time and the slope on the whole rise, so one noisy reading does not
  decide them. A load shedding of up to 15 minutes is left out of the heating time; a longer
  one makes the cycle disturbed. The heating switched off for up to 15 minutes (a central load
  shedding does it again and again during a preheat) and a target lowered for less than
  2 minutes (a scheduler applying two slots in a row) do not end the cycle either. A comfort
  slot applied during a load shedding starts the cycle when the shedding ends.

With a live mode, the card reads the period from the recorder, runs every mode on it and
shows them side by side: cycles detected, learnable ones, their median slope and dead time.
Navigate the timeline to compare another period (up to 7 days at once). Open a *rise fit*
cycle to see how well the model fits it: its error (RMSE, in °C; good fits stay around
0.03 °C and above 0.15 °C a cycle is not learnable) and the share of the rise it explains
(R², from 0 to 1; below 0.5 a cycle is not learnable).

Nothing is stored and learning does not change: cycles found live cannot be excluded.

### Choosing the mode IHP learns from

The **Learned** button names the mode IHP learns from (the rise fit until you choose).
The comparison also shows, for each mode, the preheats IHP drove while learning from it, its
prediction confidence over them and their typical arrival (negative is early, positive late):
the way to tell which mode gets your room warm on time.

An administrator can choose **Learn from it** on another mode. After a confirmation, IHP
forgets the stored cycles, learned slopes and dead time of the device and learns them again
from the recorder history with that mode, as a learning reset does. The measured arrivals
and your exclusions are kept (an exclusion matches a cycle by its start time, which can differ
from one mode to the other). The choice survives restarts and learning resets; choose the
other mode to go back.

![Detection modes compared](images/card-compare-en.png)

## Excluding or including a cycle

A shower, an oven or a window left open can make a cycle much faster or slower than your
room really is. Open the cycle and choose **Exclude from learning**: IHP learns its slopes
and dead time again right away, without that cycle.

The details of a cycle that is not learned from offer **Include in learning** instead, whether
you excluded it or IHP left it out (disturbed, no clear rise, warmed abnormally fast…). IHP
then learns from it, and the details recall why it would have left it out. A cycle without a
heating slope has nothing to learn, so it cannot be included. Only administrators can change
what IHP learns from.

Your choice survives a restart, the daily extraction of cycles and a learning reset: IHP
keeps it apart from the cycles and applies it whenever it learns. If you exclude the only
cycle of an hour, that hour uses the global slope. If no cycle is left to learn from, the
slopes go back to their default and the dead time to the **Initial Dead Time** setting.

An exclusion is forgotten once its cycle is older than the retention period (the
*history lookback* setting, 30 days by default), like the cycle itself.

## Cycles stored in an older format

IHP 0.7.1 started recording, with each cycle, whether the thermostat reported a disturbance,
whether the room warmed up, the temperature at the end of the dead time, the slot a late
preheat was heating for and the plateau that ends the heating phase. Cycles stored by an
earlier version have none of these. IHP still learns from them, with the former rules: it
cannot tell a disturbed one from a good one, a slot reads them under the wrong hour, and a
plateau lowers their slope.

The card marks them **Older format** and, above the table, counts them and lists what they
miss. **Exclude these cycles** excludes all of them at once, and IHP learns again from the
others. Use the **Older format** filter to look at them first.

An exclusion made this way lasts as long as the cycle stays in the older format.
[Learning again from the history](#learning-again-from-the-history) brings those still in the
recorder (10 days by default) to the current format, and IHP learns from them again. The others
stay excluded until they leave the retention window. **Learn from them again** undoes the exclusion of all of them.

## Learning again from the history

**Learn again from the history**, at the bottom of the card, is for administrators. IHP reads
every day still in the recorder again (10 days by default), updates the cycles of these days,
then its slopes and its dead time. Use it when the room heated but the card shows no cycle, or
to bring the cycles stored in an older format up to date.

It loses nothing: the cycles the recorder no longer has, the measured preheat arrivals and the
cycles you excluded are kept. The history is read in the background, which can take a few
minutes.

Tick **Also forget the rest** to start over, for example after changing a radiator: the older
cycles and the measured arrivals are dropped too. The card says how many cycles are lost for
good, as Home Assistant keeps nothing they could be rebuilt from. The days still in the recorder
are learned from again. The `intelligent_heating_pilot.reset_learning` action does the same.

## Permissions

Every user can see the card. Only an administrator can exclude cycles or reset the learning;
other users see the buttons replaced by a note.

## Phone and language

The card follows your Home Assistant language (English or French) and theme. At phone width
the tiles go to two columns, the timeline shows 24 hours and the cycle table becomes a list.

![The card at phone width, in French, dark theme](images/card-phone-fr-dark.png)

## For custom dashboards: the WebSocket API

The card reads everything through WebSocket commands you can use too. All are prefixed with
`intelligent_heating_pilot/`:

| Command | Parameters | Returns |
| --- | --- | --- |
| `instances` | – | the IHP devices with their climate entity, schedulers, enabled state, sensor entity ids and detection modes |
| `cycles` | `entry_id` | every stored cycle with its values, derived values, contextual hour, learning verdict, exclusion and format |
| `slopes` | `entry_id` | the global slope and, for each hour, its learned slope, cycle counts and whether it is rejected |
| `preheats` | `entry_id` | the preheat IHP is driving, if any, the measured arrivals (with the learning mode of each), the prediction confidence and `confidence_by_mode` |
| `cycles/set_excluded` | `entry_id`, `start_times`, `excluded` | how many cycles changed (administrators only) |
| `cycles/include` | `entry_id`, `start_times` | how many more cycles are learned from (administrators only) |
| `cycles/exclude_outdated` | `entry_id` | how many cycles were excluded (administrators only) |
| `cycles/detect` | `entry_id`, `start_time`, `end_time`, `mode` | the cycles `mode` finds on the period, read live from the recorder (at most 14 days), with a summary of every mode; nothing is stored |
| `cycles/set_learning_mode` | `entry_id`, `mode` | whether the mode changed, and the mode the device now learns from; the device relearns from the recorder (administrators only) |
| `cycles/relearn` | `entry_id`, `forget` (`false` by default) | learns again from the recorder history, in the background; `forget` first drops everything learned, as `reset_learning` does (administrators only) |

A cycle is identified by its start time (`id`, ISO 8601 in UTC).
