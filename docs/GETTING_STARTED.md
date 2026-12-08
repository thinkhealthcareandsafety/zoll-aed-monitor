# Getting started: from zero to logged in (new teammates)

For anyone who joins the AED Cabinet Monitor project. Follow the steps **in order**. Each step says **where** it runs: on **your Windows PC** (PowerShell) or **on the Pi** (the prompt looks like `sumit@aedpi:~ $`). If a step fails, go to section 12.

> **Passwords are not in this repository, on purpose.** Anyone who can read GitHub (and everyone you add later) could read a password stored here, and it would stay in the history forever. Ask **Sumit** for the Pi and dashboard passwords: he gives them to you privately (in person, or through the company password manager). Where this guide says `<PI-PASSWORD>` or `<DASHBOARD-PASSWORD>`, use those. Never paste them into GitHub, chats with other people, or screenshots.

---

## 0. What you need

| Item | How to get it |
|---|---|
| A Windows PC | Windows 10 or 11 (the steps were written on Windows 10) |
| A GitHub account | Create one at github.com, then **ask Sumit to add you** to the repository `thinkhealthcareandsafety/zoll-aed-monitor` |
| A Tailscale account | Sumit **invites you** (section 3). Do not create a separate Tailscale network of your own |
| The Pi passwords | From Sumit, privately (see the box above) |
| Internet | Both your PC and the Pi need it |

## 1. Install the tools on your PC (once)

1. **Windows PowerShell** is already installed. Open it: press the **Windows key**, type `PowerShell`, press Enter. The window shows a line like `PS C:\Users\YOURNAME>`.
2. **Check the SSH program** (it logs you in to the Pi). Type:
   ```powershell
   ssh -V
   ```
   It should print a version such as `OpenSSH_for_Windows...`. If it says "not recognized": **Settings, Apps, Optional features, Add a feature, "OpenSSH Client", Install**, then try again.
3. **Install Git for Windows** (to download the code): `https://git-scm.com/download/win`. Accept all the default choices. Check in a **new** PowerShell window:
   ```powershell
   git --version
   ```
4. **Install Tailscale for Windows**: `https://tailscale.com/download/windows`. Run the installer (section 3 shows how to sign in).
5. *Optional but recommended:* **Visual Studio Code** (`https://code.visualstudio.com`) to read and edit the code. The tests and the demo run on Linux (the Pi or WSL), see section 9.

## 2. Get access to the code (GitHub)

1. Give your GitHub user name to Sumit. He adds you in the repository: **Settings, Collaborators (or Teams), Add people**. You get an email: **accept the invitation**.
2. Download the code. In PowerShell, pick a folder (for example your Documents) and run:
   ```powershell
   cd $HOME\Documents
   git clone https://github.com/thinkhealthcareandsafety/zoll-aed-monitor.git
   cd aed-monitor
   ```
   A browser window opens the first time to sign in to GitHub: sign in and allow it. (If it asks for a password in the console, use a *personal access token* instead of your account password: GitHub, Settings, Developer settings, Personal access tokens.)
3. Tell Git who you are (once):
   ```powershell
   git config --global user.name "Your Name"
   git config --global user.email "you@example.com"
   ```
4. Check: `git log --oneline -3` shows the newest changes.

**Rules for the code:** work on the branch **`main`** only; one small change per commit with a clear message; update `CHANGELOG.md` and the matching document in the same commit; **never commit passwords, keys, tokens or phone numbers** (`aedmon_config.json`, the `data/` folder, backups and `my-kit` are blocked by `.gitignore`: leave it that way).

## 3. Tailscale: the private network to the Pi

Tailscale lets your PC reach the Pi from anywhere, safely, with no open ports. Everyone uses **the same company Tailscale network**.

**A. Get invited (Sumit does this once for you)**
1. Sumit opens `https://login.tailscale.com/admin/users`, clicks **Invite users**, and enters your email.
2. You get an email. Click the link and **sign in with that same email** (Google, Microsoft or Apple login).
3. *Note:* the free Tailscale plan allows only a few users. A bigger team needs a paid plan (Sumit decides).

**B. Sign in on your PC**
1. Open the **Tailscale** icon in the Windows taskbar (bottom right, near the clock; click the `^` arrow if you do not see it).
2. Click **Log in**. The browser opens: sign in with the account you were invited with. Say **Connect**.
3. The icon shows **Connected**. Check in PowerShell:
   ```powershell
   tailscale status
   ```
   You should see the company devices, including the Pi (its name starts with `aedpi`). If a device shows `offline`, the Pi is off or has no internet.
4. **Find the Pi's name:** it is the first column of `tailscale status` for the Pi, or on `https://login.tailscale.com/admin/machines`. The full name looks like `<pi-name>.<tailnet>.ts.net`. Write it down; this guide calls it `<PI-NAME>`.

**C. If the Pi is not on Tailscale yet (done once, on the Pi)**
1. Log in to the Pi (section 4), then install and start Tailscale:
   ```bash
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up --hostname=aedpi
   ```
2. It prints a link. Open it in your PC's browser, sign in, press **Connect**.
3. **Two Pis must never share one identity.** Never copy the Tailscale state from one Pi to another. Give every Pi its own name. If a dead Pi still appears in `https://login.tailscale.com/admin/machines`, open its `...` menu and choose **Remove**.
4. For the secure dashboard (HTTPS), one setting is needed once: `https://login.tailscale.com/admin/dns`, scroll to **HTTPS Certificates**, press **Enable HTTPS**.

## 4. Log in to the Pi (SSH)

The Pi has two addresses you can use. **Try the first; use the second if the first fails.**

| Way | Command (on your PC) | When |
|---|---|---|
| Through Tailscale (works from anywhere) | `ssh sumit@<PI-NAME>` | Tailscale is **Connected** on your PC (section 3) |
| Through the office network | `ssh sumit@<PI-ADDRESS>` | You are on the same Wi-Fi or cable as the Pi. Find the address on the Pi's screen ("My IP address is ..."), on the router's device list, or with `ssh` through Tailscale and then `hostname -I` |

1. Run the command, for example `ssh sumit@<PI-NAME>`.
2. The first time it asks **"Are you sure you want to continue connecting (yes/no)?"**: type `yes` and press Enter.
3. It asks for the password: type `<PI-PASSWORD>` and press Enter. **Nothing appears while you type: that is normal.**
4. You are in when the prompt changes to `sumit@aedpi:~ $`. Everything you type now runs **on the Pi**.
5. To leave: type `exit`.

*(A Pi that was set up with the automatic kit uses the user `aed` and your SSH key instead of a password: `ssh -i <path-to-your-key> aed@<PI-NAME>`. See `provision/README.md`.)*

**Better than a shared password:** once you are in, add **your own SSH key**, so you never type the password again and Sumit can later switch the password off:
```powershell
ssh-keygen -t ed25519
type $HOME\.ssh\id_ed25519.pub | ssh sumit@<PI-NAME> "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
```
(The first command makes your key: press Enter at every question. The second copies the public part to the Pi.) After this, `ssh sumit@<PI-NAME>` logs you in without a password.

## 5. Look around on the Pi

Run these **on the Pi** to learn the layout:

```bash
cd ~/aed-monitor            # the program lives here
ls                          # the files
systemctl is-active aed-monitor     # "active" means the monitor is running
git log --oneline -3        # which version of the code is on this Pi
hostname -I                 # the Pi's network addresses
uptime -p                   # how long it has been on
df -h /                     # disk space
```

The important folders and files:
- `~/aed-monitor/aedmon.py`: the monitor and its web server.
- `~/aed-monitor/aedmon_config.json`: the settings and secrets (**never** copy this to GitHub).
- `~/aed-monitor/data/`: the history database, snapshots and logs.

## 6. Open the dashboard

The dashboard is switched **off** until you ask for it (it saves power and is safer).

1. **On the Pi:**
   ```bash
   cd ~/aed-monitor && python3 aedmon.py --dashboard 60
   ```
   This switches it on for 60 minutes. (`--dashboard always` keeps it on; `--dashboard off` switches it off.)
2. **On your PC**, in a browser, open the **https address** it prints. It looks like `https://<PI-NAME>/`. Tailscale must be **Connected** on your PC.
3. It asks to log in: the **user name can be anything** (for example `team`); the password is `<DASHBOARD-PASSWORD>`.
4. You see the Overview. The sidebar bottom shows the software **version**.

If the page says "502" or does not open, the dashboard is off: run step 1 again.

## 7. The daily commands (all run on the Pi)

| What | Command |
|---|---|
| Is the monitor running? | `systemctl is-active aed-monitor` |
| Recent log lines | `journalctl -u aed-monitor --since "-30min" --no-pager \| tail -30` |
| Restart the monitor (takes 1 to 2 minutes) | `sudo systemctl restart aed-monitor` |
| Switch the dashboard on for an hour | `cd ~/aed-monitor && python3 aedmon.py --dashboard 60` |
| Update to the newest code | `cd ~/aed-monitor && git pull && sudo systemctl restart aed-monitor` |
| Make a backup | `cd ~/aed-monitor && ./backup.sh` |
| Restore a backup | `cd ~/aed-monitor && ./restore.sh <file>.tgz` |
| Reboot the Pi (never power off remotely) | `sudo reboot` |
| Temperature and power warnings | `vcgencmd measure_temp; vcgencmd get_throttled` (`throttled=0x0` is good) |
| Which sound cards exist | `arecord -l` |
| Look at a pin (door sensor on 17, button on 27) | `pinctrl get 17` |

**Important rules on the Pi:**
- **Never run `sudo poweroff` or `sudo halt` over SSH.** If you power it off remotely, nobody can switch it on again. Use `sudo reboot`.
- Run **one command at a time** and read the result.
- Paste **one line** at a time. Do not paste the *output* of a command back into the Pi.
- Do not run the monitor tools (`beepcal.py`, `camtest.py`) while the service is running: stop it first with `sudo systemctl stop aed-monitor`, and start it again afterwards.

## 8. Checking the hardware (on the Pi)

| Part | Check | Good result |
|---|---|---|
| Camera | `rpicam-hello --list-cameras` | a camera is listed (for example `ov5647`) |
| Microphone | `arecord -l` | a card named `sndrpigooglevoi` (I2S) or `USB Audio` |
| Microphone level | stop the monitor, then `arecord -D hw:CARD=sndrpigooglevoi,DEV=0 -f S32_LE -r 48000 -c 2 -d 3 /tmp/t.wav` and check the peak (see `COMMANDS.md`) | a big number on the left channel |
| Door sensor | watch `pinctrl get 17` while moving the magnet | `lo` with the magnet near, `hi` away |
| Power | `vcgencmd get_throttled` | `throttled=0x0` |
| Network | `nmcli -t -f DEVICE,STATE dev` | `eth0` or `wlan0` connected |

More detail and wiring pictures: `docs/hardware.md` and `docs/img/`.

## 9. Work on the code

**Where things run.** You can edit the code on your Windows PC (for example in VS Code), but the program itself (`aedmon.py`) and the tests only run on **Linux**: the Pi, a Linux PC, or **WSL** (Linux inside Windows: PowerShell as administrator, `wsl --install`, restart). They do **not** run directly in Windows PowerShell.

1. **On your PC**, in the `aed-monitor` folder: `git pull` to get the newest code.
2. Edit the files (VS Code: `code .`).
3. **Run the tests on Linux** (the Pi over SSH, or WSL), in the `aed-monitor` folder:
   ```bash
   python3 -m unittest tests.test_door -v
   bash tests/test_firstboot.sh
   ```
4. **Try it without hardware** (on Linux; it simulates a cabinet):
   ```bash
   python3 aedmon.py --demo --config /tmp/demo.json --data /tmp/demo-data --port 8099
   ```
   Then in another window `python3 aedmon.py --show-password --config /tmp/demo.json --data /tmp/demo-data` shows the test password. Open `http://127.0.0.1:8099/` (on the Pi through a Tailscale address, or in WSL on the same PC).
5. **Commit and push from your PC:**
   ```powershell
   git add -A
   git commit -m "Short clear message about what you changed and why"
   git push
   ```
6. **On the Pi**, update: `cd ~/aed-monitor && git pull && sudo systemctl restart aed-monitor`, then check the dashboard.

Read `docs/PROJECT_CONTEXT.md` for how the code is organised and `docs/HANDOVER.md` for what the project needs next.

## 10. Set up a brand new Pi

Two ways:
- **By hand** (safe, about an hour): the section "New Pi from scratch" in `README.md`.
- **Automatically** (new, first version): `provision/README.md`. Copy one folder onto a drive that has Raspberry Pi OS Lite; the Pi sets itself up. Test it on a spare drive first.

Always: give each Pi its **own name**, never copy Tailscale identity between Pis, make a backup before changing anything, and use a **high-endurance SD card or a USB SSD** (ordinary cards and pen drives can fail).

## 11. Where to find things

| What | Where |
|---|---|
| This guide | `docs/GETTING_STARTED.md` |
| Overview for the software team | `docs/HANDOVER.md` (and `.pdf`) |
| How the code works, rules, API | `docs/PROJECT_CONTEXT.md` |
| Every command and where it runs | `COMMANDS.md` |
| The story, evidence, plan | `docs/RESEARCH_REPORT.md` |
| Wiring pictures, parts | `docs/hardware.md`, `docs/img/` |
| Security now and later | `docs/security.md` |
| Changes per version | `CHANGELOG.md` |

## 12. Problems and fixes

| What you see | What it means and what to do |
|---|---|
| `ssh: Could not resolve hostname` | Wrong name. Check `tailscale status`; Tailscale must be Connected. Or use the Pi's address on the office network. |
| `Connection timed out` | The Pi is off or offline, or Tailscale is not connected. Check `tailscale status` for `offline`. Look at the Pi's lights; ask on site. |
| `Permission denied` | Wrong password or user. The user is `sumit` (or `aed` for kit-built Pis). Retype the password carefully (nothing shows). |
| `WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED` | The Pi was rebuilt. If you know it was, run `ssh-keygen -R <PI-NAME>` and connect again. If you did not expect it, stop and tell Sumit. |
| `Connection reset` or window closes during a long job | The network dropped. Log in again and check with `tail` or `ps`. Safe to re-run installers: they resume. |
| `command not found` for a command you pasted | You pasted *output* instead of a command, or you are on your PC instead of the Pi. Check the prompt first. |
| Dashboard page `502` | The dashboard is off. On the Pi: `python3 aedmon.py --dashboard 60`. |
| Dashboard unstyled, stuck on "Connecting" | The monitor program is older than the page. Restart it: `sudo systemctl restart aed-monitor`. |
| `git pull` says local changes would be overwritten | Someone edited files on the Pi. Look with `git status`; ask before discarding anything. |
| Camera error or "No flash yet" | `rpicam-hello --list-cameras` shows the camera? If not, check the 15-pin ribbon cable (power off first). |
| No sound / `arecord -l` shows nothing | Check the microphone wires (`docs/img/inmp441_wiring_pi3bplus.png`) and that `dtoverlay=googlevoicehat-soundcard` is in `/boot/firmware/config.txt`. |
| The Pi does not start (no green light) | Probably the SD card or drive. Try another one; restore from a backup. |

**Who to ask:** Sumit (project owner). Bring the exact message you saw and the command you ran.

## 13. Your first-day checklist

- [ ] GitHub access works and `git clone` succeeded.
- [ ] Tailscale shows **Connected**, and `tailscale status` lists the Pi.
- [ ] You logged in to the Pi (`ssh sumit@<PI-NAME>`) and saw the `sumit@aedpi` prompt.
- [ ] You added your own SSH key (section 4) and logged in without a password.
- [ ] You switched the dashboard on, opened it in the browser and found the version number.
- [ ] You ran `systemctl is-active aed-monitor` and read the log.
- [ ] You read `docs/HANDOVER.md` and `docs/PROJECT_CONTEXT.md`.
- [ ] You know the two rules: no secrets in GitHub, no `poweroff` over SSH.
