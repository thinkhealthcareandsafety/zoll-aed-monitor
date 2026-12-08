# ZOLL AED Plus: how it signals its status

Research notes, 2026-12-08. Goal: know exactly what a camera and microphone in the cabinet can see and hear on a ZOLL AED Plus, before we build the `zoll_aed_plus` profile (see [aed-profiles.md](aed-profiles.md)).

**Sources.** ZOLL's own Administrator's Guides (the PDFs are not stored in the repository):
- AED Plus Administrator's Guide 9650-0301-01 **Rev. YE** (March 2024), the main source. Page numbers below are the printed pages of this guide.
- Fully Automatic AED Plus Administrator's Guide 9650-0311-05 Rev. G (September 2023). Same standby behaviour, word for word.
- AED Plus Administrator's Guide 9650-0301-06 Rev. B (September 2012). Same standby behaviour. Older batteries rule (see below).

Nothing here has been checked on a real unit yet. Items marked **(verify)** must be measured on a unit before we rely on them.

## The big differences from the Defibtech

| | Defibtech Lifeline (today) | ZOLL AED Plus |
|---|---|---|
| Visual signal | ASI LED that **flashes** (green every ~5 s, red double blink) | a **status window** on the left side of the handle that shows a **static** symbol: green check or red X |
| Ready | green flash every ~5 s | green check |
| Not ready | red double blink + chirps | red X (+ a beep once a minute for low battery) |
| Dead or missing battery | ASI dark, silent | **red X** (fail-safe, see below) |
| How often the AED checks itself | daily, weekly, monthly, quarterly | **every 7 days** by default (can be set to every 1 to 7 days), plus a monthly 200 J test |
| Batteries | one battery pack | **10 × CR123A** lithium cells (Duracell, USA made), all replaced together |
| Pad expiry | not reported | not reported |
| Sound | rising chirp ~2100 to 2760 Hz, windows of 6 chirps every 30 min | a beep **once every minute** while off (pitch, length and shape unknown: **verify**) |

The detector we built for the Defibtech (25 fps, brightness jump, colour of a flash) does **not** work for the ZOLL. There is nothing to flash. We need a detector that reads a still symbol: check, X, or unclear.

## Status indicator window

- Location: "the unit's status indicator window (located on the left side of the handle)" (p. vii safety list, p. 20).
- Meaning (p. 4, Table 1): "Illuminated check mark indicates the unit passed its last self test and is ready for use." "Illuminated 'X' indicates unit has failed its self test and is not ready for use."
- The guide says "displays", "appears" and "illuminated". It never says the check flashes. One dealer blog says "flashing green checkmark"; ZOLL's own text does not. Treat it as **static** until we see a unit **(verify)**.
- After power-on (p. 20): "The status indicator ... initially displays a red 'X' which changes to a green check within 4 to 5 seconds after the AED Plus is turned on."
- After setting up (p. 14, step 9): "Turn the AED Plus unit off. Wait 2 minutes. Verify that the green check symbol appears in the status indicator window and that the unit does not emit a beeping tone." So the window may show something unsettled for up to 2 minutes after the unit is switched off: our detector must wait (hysteresis) before it trusts a change.
- **Dead battery shows a red X** (p. 19, Table 3): "Dead Battery: Status Indicator has red 'X' indicating failure to operate (when off)." The window therefore shows the X even with no usable power. This points to a fail-safe design where the check needs power and the X is the resting state. Good for us: unlike the Defibtech, a dead battery is **not** a dark, silent fault. **(verify)**: take all batteries out and photograph the window.
- Is the window lit or does it need room light? Not stated. "Illuminated" suggests light, but a symbol that stays visible with a dead battery cannot be lit by the battery. Most likely a reflective display that needs ambient light. This decides whether the camera needs a small light in the cabinet at night **(verify)**: photograph the window in a dark cabinet with and without the camera's own light.

## Sounds while the unit is off (in the cabinet)

- Low battery (p. 19): "When a low battery condition occurs, the AED Plus: emits an audible alarm or 'beep' once every minute, if the AED Plus is off; issues the CHANGE BATTERIES audio prompt, if the AED Plus is on; displays a red 'X' in the status indicator window."
- Troubleshooting (p. 22, Table 5) lists "Beeping noise when AED Plus is off" with the action "Remove AED Plus from service and replace batteries ... If beeping continues, contact ZOLL Technical Service." So batteries are the expected cause, but beeping that survives new batteries means another fault.
- Safety list (p. vii): "DO NOT use or place the AED Plus unit in service if the unit emits a beeping tone."
- Not stated in any guide: whether a failed self-test for **other** reasons (pads unplugged, electronics) also beeps, or only shows the red X. Dealer sources say the minute beep is mostly battery **(verify)**: unplug the pads, run a manual self-test, switch off, listen for 10 minutes.
- Not stated: pitch, length, whether it is a plain tone or a chirp, whether it ever stops (the Defibtech runs in windows), how many days it continues before the cells are flat **(verify with `beepcal.py`)**.
- How much warning: at the red X the batteries still hold about 9 shocks ("End of life designated by Red X (typical remaining shocks = 9)", p. 29). Not much: a low-battery alert is urgent.

What this means for the microphone: our current audio settings expect a rising chirp (`sweep`) of at most 0.4 s around 1800 to 3150 Hz, and a 10 s rhythm. A ZOLL beep once every 60 s will very likely be rejected by those settings. The profile must carry its own audio defaults, set from a recording.

## Sounds while the unit is on

Spoken prompts (p. 6, Table 2), all loud through the speaker:
- "UNIT OK": passed its power-on self-test.
- "UNIT FAILED": failed the power-on self-test, not usable.
- "CHANGE BATTERIES": battery too low for use, replace now.
- During a rescue: "CHECK RESPONSIVENESS", "CALL FOR HELP", "PLUG IN CABLE", "CHECK ELECTRODE PADS", CPR metronome beeps and more.

When the unit is on, the window shows the green check (it turns from X to check within 4 to 5 s). So the camera **cannot** tell "on" from "ready" by the window, unlike the Defibtech where a steady light means "on". Ways to detect "AED taken out / switched on": the door sensor, the AED missing from the camera picture, or loud speech and metronome beeps on the microphone.

## Self-tests (p. 14 to 16)

| Test | When | What it checks | Result shown |
|---|---|---|---|
| Battery installation | whenever batteries are put in | pads connected, ECG, charge and discharge at **200 J**, processor and software, CPR sensor, audio; then asks for the Battery Reset Button | check or X |
| Power-on | every time it is switched on | battery capacity, pads connected, ECG, charge/discharge at 2 J, processor, CPR sensor, audio | "UNIT OK" or "UNIT FAILED"/"CHANGE BATTERIES", then check or X |
| Manual | hold On/Off for **5 s** | as power-on at 200 J, plus display and all lights | LCD shows software version |
| Automatic | every **7 days** by default; configurable to every 1, 2, 3, 4, 5, 6 or 7 days | battery capacity, pads connected, ECG, charge/discharge at 2 J, processor, CPR sensor, audio | check or X |
| Automatic monthly | once a month, software 5.32 or later | as above at 200 J | check or X |

Important consequences:
- **The window only changes after a self-test.** If someone unplugs the pads on a Monday after the weekly test, the AED keeps showing the green check until the next test, up to 7 days later. No camera or microphone can see this sooner from the AED itself. We should ask customers to set the automatic self-test interval to **1 day** (done with ZOLL's configuration software over the IrDA port; check with the ZOLL dealer). This is the single biggest improvement in detection time and costs us no code.
- The manual self-test and the monthly test fire the defibrillator at 200 J and use battery. Never automate a manual test.
- Software version matters. Version 5.32 or later: batteries are replaced every 5 years or when the unit asks, and the monthly test exists. Older: batteries every 3 years regardless, no monthly test (p. 15, 17). The battery expiry default in our profile depends on this. Record the software version (shown on the LCD in a manual self-test) per cabinet.

## Pads (electrodes)

- Pre-connection is checked: "If the electrodes are not connected to the AED Plus unit, the device will fail the self test and display a red 'X'" (p. 13).
- Expiry is **not** checked by the unit. The guide only tells the owner to "Verify that electrodes are within their expiration date" (p. 19). So, as for the Defibtech, our pad expiry calendar is the only automatic check.
- Pads used: CPR-D-padz (adult, with CPR sensor), Stat-padz II (adult), Pedi-padz II (child under 8 years or 25 kg). The shelf life is printed on each package; we use the date on the package, not a model default.

## Batteries

- 10 × CR123A lithium manganese dioxide cells. ZOLL now says "Duracell Coppertop CR123 batteries, made in the USA" only (p. 17); the 2012 guide still allowed any "consumer type 123A Photo Flash" cell. Use cells within 1 year of their manufacture date.
- Replace all 10 together, then press the **Battery Reset Button** in the battery compartment within 15 s when the unit asks. If it is not pressed, the unit assumes the old cells were put back (p. 18). The unit only estimates the charge left from this counter, so a forgotten reset makes the red X come early, and a reset with used cells makes it come late.
- Life: typical 5 years in standby with weekly self-tests (p. 29). Daily self-tests will shorten this; ask ZOLL by how much.
- Expiry default for our calendar: 5 years from installation (software 5.32+), 3 years (older software).

## Environment (p. 28)

- Operating temperature 0 to 50 °C. Storage −30 to 70 °C. Humidity 10 to 95 % non-condensing.
- So the cabinet climate warning levels can stay as for the Defibtech (warn at about 5 °C and 45 °C, above 90 % humidity).

## Owner's maintenance checklist (p. 19 to 20)

Our maintenance log should offer these items for a ZOLL cabinet:
- green check showing in the status window;
- unit clean, undamaged, no cracks or loose parts;
- pads connected to the AED and sealed in their package, within date;
- cables free of cracks, cuts, exposed wires;
- turn the unit on and off and check the green check returns;
- batteries within date;
- supplies present (razor, mask, gloves, spare batteries).

## Semi-automatic and fully automatic

The fully automatic model has no shock button (it shocks by itself). In standby the two models behave the same: same window, same once-a-minute beep, same self-test schedule. One profile covers both. Record which one is in the cabinet, for the help texts.

## Status mapping for the ZOLL profile (proposal)

| What the camera sees / microphone hears | Status shown | Alert |
|---|---|---|
| green check, steady for at least 2 minutes | Ready | none (recovery alert if it was not ready) |
| red X, steady for at least 2 minutes | Not ready (failed self-test, low or dead battery, pads unplugged) | yes |
| red X + a beep about every 60 s | Not ready, **low battery**: replace all 10 cells | yes, urgent |
| beep about every 60 s while the window shows the check | Check the unit: beep heard but window says ready | yes (should not happen: means the camera or the window is wrong) |
| window not readable (blocked, too dark, AED moved) | Unclear | after a grace period |
| AED not in its place / door open + loud voice prompts | AED in use or taken out | yes |

The X does not tell us which fault it is. The help text lists the causes in the order of Table 5: batteries, pads not connected, other failure (manual self-test; if it fails again, remove from service and call ZOLL).

## What we still need from a real unit

1. Photos and a 30 s video of the window in each state, in the cabinet, day and night, with and without a light: ready; red X with all batteries out; red X with pads unplugged (after a manual self-test); during power-on (X to check). The detector is trained and tested on these.
2. Audio, 10 minutes, cabinet microphone at its real distance: low battery beep (hard to make on purpose: ask the dealer for a nearly spent battery set or a ZOLL test pack); pads unplugged after a self-test (to learn whether it beeps at all); "UNIT OK" and "UNIT FAILED" prompts.
3. The window's size and where the camera can see it from with the cabinet door closed (it is on the side of the handle, not the front).
4. From the customer: software version (manual self-test), self-test interval currently set, which pads they use.
5. From ZOLL or the dealer: does any fault other than low battery beep? How long does the low-battery beep last? Can the self-test interval be set to 1 day on these units, and what does it cost in battery life?
