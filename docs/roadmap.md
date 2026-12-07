# Roadmap to enterprise level

## Done
- Monitor: camera flash detection and beep detection, alerts (Telegram, WhatsApp, email, webhook, ping URL)
- Dashboard redesign, accessibility, loading / error / offline states
- Pads and battery expiry reminders
- Defibtech double-blink and chirp-window handling
- Software watchdog, Wi-Fi watchdog, one-command install and update
- Login lock-out, request-forgery check, content security policy, Tailscale HTTPS script

## Remaining (priority order)
1. Soak test: 2 weeks on the 3B+; count missed flashes, false alarms, missed beeps, restarts, power cuts
2. Hardware reliability: hardware watchdog, read-only or industrial SD card, heat-managed enclosure
3. ~~Central fleet system~~ first version done in 4.10.0 (see central-server.md); still to do there: call list and log, maintenance log, staged updates, two-factor login
4. User accounts, roles, audit log, optional two-factor login
5. Signed updates, staged rollout, rollback
6. Emergency call button: baresip, per-cabinet call list, call log
7. ~~Door sensor code (GPIO17) and the Cabinet card~~ (done in 4.4.0)
8. Alert escalation and acknowledgement
9. False-alarm button and weekly false-alarm rate
10. Maintenance log and "due soon" list. Base it on the Defibtech operator's checklist (DDU-2000 manual p. 29, 34): ASI flashing green; unit and accessories free of damage and dirt; pad and battery expiry dates; spare battery pack and pads available; **after each use**: run a manual self-test, replace the pads, download the data log (data card or USB with DefibView) and give it to the care provider. Never automate the manual self-test (it uses about one shock of battery energy).
11. Automated tests saved in the repo (detector, server, UI) and a 10-site simulation
12. Installation guide, service manual, privacy note, legal review (India, Malaysia)
13. Support tools: remote logs, runbook, monitoring of the central system
14. Test and finish the automatic new-Pi kit (`provision/`), then a ready-made image built by GitHub Actions and one-time enrollment instead of shared keys


## Status after 4.11.0 (central platform)
Built and tested with simulated cabinets: dashboard, site pages with pictures, live sensor cards, maintenance log (kind list, tasks, due list), false-alarm flag and rate, readings CSV, platform health, central call list (validation only).
Not built: alert escalation chain, on-call schedule, quiet hours and snooze; incident record; spare stock and the Defibtech checklist; PDF reports and scheduled e-mail; sending the call list to the Pi and a central call log / test call; settings versioning and "replace a box"; camera duty-cycle display ("verified X ago", "camera window missed"); staged signed updates and the Updates page (no remote code update must be enabled without signing); two-factor login, OIDC, read API and webhooks, languages; power-cut and tamper alerts, health score, AED self-test log; ZOLL profile (`aedprofile.py`); fan control, speaker, front light, weight sensor; `--set-password`, encrypted secrets, splitting `aedmon.py`, 100-cabinet simulator and soak test.
