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
