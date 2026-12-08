# AED profiles: supporting more than one AED model

Status: **first version built** (2026-12-08): setting `aed.profile` (`defibtech_lifeline` default, `zoll_aed_plus`), the ZOLL window reader in `zollwindow.py` (shared with `zolltrain.py`), ZOLL status texts; see *5. Switch the monitor to the ZOLL* in [zoll-camera-training.md](zoll-camera-training.md). Design notes below (2026-11-25). The ZOLL facts from the manuals are in [zoll-aed-plus.md](zoll-aed-plus.md) (2026-12-08). Goal: the monitor supports other AED models (first target: **ZOLL AED Plus**) without a rewrite. Today everything assumes the Defibtech Lifeline: a flashing status LED and a chirp pattern. A "profile" collects everything that is specific to one model.

## What a profile contains
| Part | Defibtech Lifeline (today) | ZOLL AED Plus (to verify) |
|---|---|---|
| Indicator type | flashing LED, green flash every ~5 s = ready, red double blink = attention, steady red, dark | a status **window** (left side of the handle) showing a **green check** (ready) or a **red X** (do not use); the manual never says it flashes (verify on a unit) |
| Visual detector | `flash`: 25 fps, brightness jump, colour of the flash | `symbol`: about 1 picture per second of a box around the window; classify check, X, blank, unclear; confirm with hysteresis |
| Audible signal | rising chirp about 2100 to 2760 Hz, windows of 6 chirps every 30 min while a fault exists | a beep once a minute when the battery is low and the unit is off (manual p. 19); whether other faults beep, and the pitch and shape, must be measured |
| Silent faults | dark light = dead or missing battery, no sound | none expected: the manual says a dead battery shows the red X (p. 19). Pads unplugged shows only at the next self-test (every 7 days by default) |
| Self-test | automatic daily, weekly, monthly, quarterly; manual self-test uses about one shock of battery | automatic every 7 days (settable to 1 to 7 days) and monthly at 200 J (software 5.32+); manual test by holding On/Off 5 s |
| Expiry defaults | pads about 2.5 years from manufacture, standard battery about 4 years standby | 10 × CR123A: 5 years (software 5.32+) or 3 years (older); pads: date on the package |
| Help text for a fault | causes list from the Defibtech manual p. 35 | ZOLL troubleshooting table (manual p. 22) |
| Maintenance checklist | Defibtech operator's checklist | ZOLL maintenance checklist (manual p. 19 to 20) |

## Proposed structure in the code
- New setting `aed.profile` (default `defibtech_lifeline`, then `zoll_aed_plus`), shown in Settings, Cabinet, next to "AED model". Stored per cabinet; the central system must carry it too.
- New module `aedprofile.py`: one small class or dict per profile with the parts above (detector name and its settings, audio defaults, status mapping, help texts, expiry defaults, checklist). The monitor reads the active profile instead of hard-coded values.
- `aedmon.py`: keep the current flash detector as `flash`. Add a `symbol` detector with the same output (a status and a "last verified" time) so `_evaluate()`, alerts, the dashboard and the camera duty-cycle design do not care which one is active.
- Audio: the profile supplies `freq_min`, `freq_max`, `sweep`, `max_len` and the expected rhythm; `beepcal.py` is run per model on a real unit.
- Dashboard: status guide, hero help text, expiry hints and the maintenance checklist come from the profile.
- Tests: replay recorded pictures and audio of every state through the detector (this also builds the replay test that is already on the roadmap).

## What must be collected before coding (needs a real unit and the manual)
1. The ZOLL AED Plus Administrator's Guide for the exact model and revision (semi-automatic or fully automatic), plus whatever ZOLL can say about the indicator and beeps in each fault.
2. For each state, a photo and a 30 s video of the indicator window in cabinet lighting, and 2 minutes of audio from the cabinet microphone: ready; battery removed; low battery; electrodes disconnected; self-test running; manual self-test; unit switched on. Record lighting too: day, night, cabinet light on and off.
3. Camera position that shows the window (it is on the side of the handle).
4. The actual ZOLL expiry rules for pads and battery.

## Acceptance
- The profile switch changes nothing for a Defibtech cabinet (same statuses, same tests pass).
- On recorded ZOLL data the detector reports ready, not ready and unclear correctly with no false "ready" for a red X.
- A real fault test on the unit (take out the battery, unplug the electrodes) raises the right alert within the agreed time.
- A soak test of at least two weeks.

## Open questions
Does the window need light (is it backlit)? Does the ZOLL show anything when the battery is completely flat? Does it beep for faults other than low battery? Which accessories (CPR-D-padz, Stat-padz) do the customers use?

Sources used so far (public ZOLL manuals, not checked on a unit): AED Plus self-test and troubleshooting pages on manualslib.com and the ZOLL manual 9650-0310-01 on zoll.com.
