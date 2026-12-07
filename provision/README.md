# New Pi automatically (the provisioning kit)

**Goal:** put a new drive in a PC, copy one folder onto it, plug it into a Raspberry Pi, and the Pi sets **everything** up by itself: its own name, the AED Monitor program from GitHub, the microphone, the watchdogs, the daily backup, and Tailscale. Nobody types anything on the Pi.

> **Status: first version. The logic is tested, but it has not yet been run on a real Pi.** Please try it on a spare drive first (section 6). Until then treat the manual steps in `README.md` as the safe way.

---

## 1. The three steps for a new Pi

1. **Write the base system** to the drive: *Raspberry Pi OS Lite (32-bit)*. Do not set a name, user or Wi-Fi in the writing tool; the kit does all that.
2. **Copy the kit:** on your Windows PC, in this folder: `.\aed-kit.ps1 copy` (it finds the drive called `bootfs`).
3. **Plug the drive into the Pi and switch on.** Wait about **10 minutes**. The Pi reboots once when it is finished.

Check the result: put the drive back in the PC and open `aed-kit\STATUS.txt` (it says `OK` or what failed) and `aed-kit\firstboot.log`.

**An honest note about step 1.** Every computer needs *some* program to write a disk image: there is no way around that. You can use any writer (Raspberry Pi Imager, balenaEtcher, `dd` on Linux or Mac). The point of this kit is that **you never have to enter any settings in it**: you write the same plain image every time, and the kit does the rest. Section 7 shows how to remove even that step.

## 2. One-time setup (about 5 minutes)

On the Windows PC, in this folder (`provision`), in PowerShell:

```powershell
.\aed-kit.ps1 init
```

It asks for: the Wi-Fi of the place where Pis start (or leave empty for a cable), country, time zone, site name, and optionally a Tailscale auth key. It makes:
- the folder **`my-kit`** (your copy of the kit, with your settings),
- **two keys** automatically: your login key for the Pis (in `my-kit-keys`) and a read-only key for downloading the program,
- and it prints **one line to paste on GitHub** (Settings, Deploy keys, "Add deploy key", leave "write access" unticked). Do that once.

Keep `my-kit` and `my-kit-keys` private. They are in `.gitignore`, so they never go to GitHub.

Optional check that the script has no typing mistakes (PowerShell, in this folder):

```powershell
$t=$null;$e=$null;[void][System.Management.Automation.Language.Parser]::ParseFile("$PWD\aed-kit.ps1",[ref]$t,[ref]$e); if($e.Count){$e}else{"syntax OK"}
```

## 3. What the Pi does by itself

When the drive starts for the first time, the Pi's first-start system (cloud-init) reads `user-data` and `network-config` from the drive, makes the user `aed` with your login key, joins the network, and runs `aed-kit/aed-firstboot.sh`, which:

1. Gives the Pi its **own name**: `aed-` plus the last 6 characters of its serial number (unique, and no clash in Tailscale).
2. Waits for the **internet**.
3. **Downloads the program** from GitHub with the read-only key.
4. Writes the **site name and place** and the microphone settings into `aedmon_config.json` (never overwrites other settings).
5. Runs **`install-pi.sh`**: packages, the monitor service, the watchdogs, the daily backup, the I2S microphone (options in `aed-provision.json`).
6. Joins **Tailscale** with the auth key (if you gave one).
6b. **Links itself to AED Central** with the cabinet's enrolment code (if you gave one with `copy -Token`), so it appears on the dashboard without anyone typing on the Pi.
7. **Removes the secrets** from the drive (the download key and the Tailscale key), writes `STATUS.txt`, and **reboots**.

If a step fails, the others still run, and `STATUS.txt` says which one failed. If everything is fine, the Pi marks itself done and never runs this again.

## 4. Settings in `aed-kit/aed-provision.json`

| Setting | Meaning |
|---|---|
| `user` | the user made on the Pi (default `aed`; must match `user-data`) |
| `hostname_prefix` | start of the Pi's name (default `aed`); or set `hostname` for a fixed name |
| `site.name`, `site.location` | shown in the dashboard and in alerts |
| `repo`, `branch` | where the program comes from (default `main`) |
| `options.i2s_mic` | set up the INMP441 microphone (default on) |
| `options.daily_backup` | nightly backup timer (default on) |
| `options.hardware_watchdog` | the Pi's own watchdog chip (test first) |
| `options.power_guard` | refuse `poweroff` (for Pis nobody can reach) |
| `options.secure_access` | after Tailscale, serve the dashboard only over Tailscale HTTPS |
| `tailscale.authkey` | optional; make one in the Tailscale admin page ("reusable" is easiest) |
| `central.url` | AED Central address (asked by `init`) |
| `central.enrollment_token` | one cabinet's enrolment code; give it per drive: `.\aed-kit.ps1 copy -Token aede_... -Site "Lobby"` (never stored in `my-kit`, removed from the drive after use) |

## 5. Security notes

- The **download key is a read-only key** shared by all Pis. It is removed from the drive after the first start, but anyone who has the drive before that can read it. It only gives read access to the program (no secrets are in the program).
- The **Wi-Fi password stays** in `network-config` on the drive (the Pi needs it). Use a cable, or a separate Wi-Fi for provisioning, if the drives travel.
- Login is by **SSH key only** (no password), and the user may use `sudo` without a password. That is normal for a key-only fleet user; keep the key in `my-kit-keys` safe.
- The Tailscale auth key is removed from the drive after use. Prefer a key that expires.
- The enrolment code is one-use and valid 24 hours; the Pi exchanges it for its own key and the code is blanked on the drive.

## 6. What is tested, and what is not

| Part | State |
|---|---|
| Reading the settings, host names, removing secrets, merging site settings, the dry run, the "already done" guard | **Tested** (`bash tests/test_firstboot.sh`, 31 checks) |
| The format of `user-data` and `network-config` | Checked as valid YAML. **Not yet run by a real Pi.** It follows the way Raspberry Pi OS Trixie reads them (the same files Raspberry Pi Imager writes), but a real test is needed |
| `aed-kit.ps1` (Windows) | Reviewed by hand; **never run**. Use the syntax check above, then try `init` and `copy` |
| The whole flow on a drive | **Not yet tested.** First try on a spare drive or the 4 GB card |

**How to test it (about 30 minutes):** take a spare drive, write Raspberry Pi OS Lite (32-bit), run `.\aed-kit.ps1 init`, add the deploy key on GitHub, run `.\aed-kit.ps1 copy`, boot a Pi with it (cable plugged in), wait 10 minutes, read `STATUS.txt`. Tell us what the log says. Likely first problems: the drive label is not `bootfs`, the user name in `user-data` differs from `aed-provision.json`, or the Pi OS version reads first-start files differently.

## 7. Making it even smarter (next steps)

1. **A ready-made image (no copy step).** A GitHub Actions job builds a Pi image that already contains the system, the program and this first-start service, every time `main` changes. Then a new Pi is: write one image, power on. (Task for the software team; needs a Debian build machine, so it cannot be done from a PC alone.)
2. ~~One-time enrollment~~ done (4.13.0): `copy -Token`.
3. **Network boot.** The Pi 3B+ can start from a server over the network (after a one-time setting), so there is no drive to write at all. Cleverest, but more to run.
4. **Self-healing.** A box that fails its checks re-runs the provisioning, or asks the centre for its settings.

## 8. Files

| File | What |
|---|---|
| `aed-kit.ps1` | Windows helper: `init` (once) and `copy` (every drive) |
| `kit/user-data` | cloud-init: the user, the login key, SSH, time zone, and the call to the first-start script |
| `kit/network-config` | Ethernet and Wi-Fi |
| `kit/aed-kit/aed-firstboot.sh` | the first-start script |
| `kit/aed-kit/aed-provision.json` | the settings of the first start |
| `../tests/test_firstboot.sh` | tests of the first-start script |
