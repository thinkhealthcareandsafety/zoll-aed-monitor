# Documentation index

| File | What is in it |
|---|---|
| [PROJECT_CONTEXT.pdf](PROJECT_CONTEXT.pdf) | PDF copy of the project context (rebuild when the markdown changes) |
| [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md) | **Start here for an AI or a new developer**: the whole system in one file |
| [RESEARCH_REPORT.pdf](RESEARCH_REPORT.pdf) | The same research report as a PDF (15 pages) for sharing; rebuilt from the markdown when it changes |
| [GETTING_STARTED.md](GETTING_STARTED.md) / [GETTING_STARTED.pdf](GETTING_STARTED.pdf) | **New teammates start here**: every step from tools and access to Tailscale, SSH login, the dashboard, daily commands and fixes |
| [../provision/README.md](../provision/README.md) | **New Pi automatically**: the provisioning kit (copy one folder onto a drive; the Pi sets itself up) |
| [HANDOVER.md](HANDOVER.md) / [HANDOVER.pdf](HANDOVER.pdf) | **For the software team**: goal, what we built, what is missing, and the tasks to connect 100+ cabinets, in simple language |
| [RESEARCH_REPORT.md](RESEARCH_REPORT.md) | **Research report**: goal, design, decisions, what we built, test evidence, problems, current status, step-by-step plan, risks, cost |
| [../README.md](../README.md) | What the project is and how to start |
| [../COMMANDS.md](../COMMANDS.md) | Every command, and where it runs (Pi or laptop) |
| [../CHANGELOG.md](../CHANGELOG.md) | What changed in each version |
| [decisions.md](decisions.md) | Choices we made and why |
| [roadmap.md](roadmap.md) | What is done and what remains for enterprise level |
| [hardware.md](hardware.md) | Parts list, wiring pictures, cabinet layout |
| [defibtech-signals.md](defibtech-signals.md) | How the Lifeline signals "needs attention" |
| [zoll-camera-training.md](zoll-camera-training.md) | Teaching the camera to read the ZOLL window (green tick or red X) with `zolltrain.py` |
| [zoll-capture.md](zoll-capture.md) | Recording a ZOLL AED Plus on the Pi with `zollcap.py`: sensors, wiring, bench and site test plan |
| [zoll-aed-plus.md](zoll-aed-plus.md) | How the ZOLL AED Plus signals its status (window, beeps, self-tests), from the ZOLL manuals |
| [central-system.md](central-system.md) | Design of the central system for many cabinets |
| [enclosure.md](enclosure.md) | First design of the box enclosure (3D-printable files in `hardware/enclosure/`) |
| [features.md](features.md) | **What the box can do today**, with the status of every feature |
| [platform-requirements.md](platform-requirements.md) | Brief for the platform (centre) team: requirements, edge-to-platform API, build order, open questions |
| [climate-sensor.md](climate-sensor.md) | Design for the cabinet temperature and humidity sensor |
| [aed-profiles.md](aed-profiles.md) | Design for supporting other AED models (first: ZOLL AED Plus) |
| [calls.md](calls.md) | Emergency call button: how it works, baresip settings that work, what is left |
| [security.md](security.md) | Security features now and what is still to add |

Rules for this repository: never commit passwords, keys or `aedmon_config.json`; one commit per change with a clear message; update `CHANGELOG.md` and these docs in the same commit as the change.
