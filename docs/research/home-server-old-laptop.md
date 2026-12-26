# An old laptop as a free home server (owner, 10 Dec 2026)

**State, 25 Dec 2026:** researched only; nothing is bought, installed or moved.

**Owner's idea:** an old laptop (4 GB RAM, 1 TB hard disk, weak battery, barely works on Windows) becomes an
always-on server at home. Strip what it does not need (the screen), run it from the mains through something that
protects it from bad power, and install Ubuntu instead of Windows.

**Short answer:** yes, it works. It is not a VPS (a rented machine in a data centre). It is a **home server**: free
to run apart from electricity, with 4 times the Oracle VM's memory, but it lives on your home power and internet.

## What it would be good for here
| Job | Oracle VM today (1 GB) | Old laptop (4 GB) |
| --- | --- | --- |
| GPT editor (Codex, about 220 MB a call) | works, tight | comfortable |
| HandNavigate browser collector (Chrome) | works with a 2 GB swap file | comfortable |
| Claude Code (needs 4 GB) | no | just enough |
| Cut-outs and video work (ffmpeg, background removal) | no | slow but possible |
| A local AI model | no | no (4 GB is too small for a useful one) |
| Always reachable, fixed address | yes | through Tailscale (below) |
| Power cuts, home internet down | not affected | stops until power is back |

It is best as a **second machine next to the Oracle VM**, not a replacement. Heavy or slow jobs go home, and the VM
stays the always-on one.

## Ubuntu
- Install **Ubuntu Server 24.04 LTS** (no desktop): it needs at least 1.5 GB of RAM to install and 5 GB of disk,
  and Ubuntu suggests 3 GB or more for real use, so 4 GB is fine
  ([Ubuntu: system requirements](https://documentation.ubuntu.com/server/reference/installation/system-requirements)).
- Windows is wiped. Copy anything you want to keep off the laptop first.
- Install from a USB stick (8 GB or more) made with Rufus or balenaEtcher on your PC. During install, turn on
  **OpenSSH server**, and use the whole disk.

## The screen, the lid and the case
- **No need to remove the screen.** Close the lid and tell Ubuntu to ignore it: in `/etc/systemd/logind.conf` set
  `HandleLidSwitch=ignore` (and `HandleLidSwitchExternalPower=ignore`), then
  `sudo systemctl restart systemd-logind`. The screen switches off when the lid is closed.
- Removing the screen is possible but risky: the hinge and display cable often carry the Wi-Fi antennas, and some
  laptops misbehave without the panel. Do it only if space matters.
- If the lid traps heat, leave it slightly open, or stand the laptop on its side or on a cooling pad.

## Power: battery, UPS, stabiliser
- **A weak or swollen battery:** take it out if it is puffy, hot or bulging. That is a fire risk, and no server is
  worth it. Many laptops run fine from the charger with no battery, but **some refuse to start without one**, so test
  yours first.
- **The laptop charger already handles India's voltage.** It is a switching adapter rated 100 to 240 V, so a
  separate voltage **stabiliser is not needed**. What the laptop does need:
  - a **surge protector** (a spike-guard strip) on the socket;
  - a **small UPS** (600 to 800 VA, the kind sold for home PCs and routers) so a short cut does not crash it.
  Without its battery, the laptop has nothing else to ride through a cut. Forum and guide advice agrees on this
  ([industrialmonitordirect](https://industrialmonitordirect.com/blogs/knowledgebase/headless-ubuntu-server-build-from-a-broken-laptop-power-guide),
  [groovyPost](https://www.groovypost.com/tips/run-laptop-without-battery-safe/)).
- Put the **Wi-Fi router on the same UPS**, or the server stays up but has no internet.
- Use the **original charger** or one of the same voltage and wattage.
- "Direct current" without the charger (a 12 V or 19 V DC UPS) exists for laptops, but it must match the laptop's
  exact voltage and plug. A normal UPS with the original charger is simpler and safer.
- In the BIOS, look for **"restore on AC power loss"** (or "power on when AC is connected"). Then the laptop starts
  by itself when power returns.

## Not cooking the CPU
- Clean the fan and vents. On an old laptop, new thermal paste on the CPU often drops temperatures a lot.
- Watch temperatures with `sudo apt install lm-sensors` and then `sensors`. Above about 85 °C for long periods is
  too hot.
- A server mostly idles. The `powersave` CPU setting and no desktop keep it cool.

## The hard disk
- A 1 TB spinning disk works but makes Ubuntu and Chrome slow. A cheap 240 to 256 GB **SATA SSD** for the system,
  if the laptop takes one, is the single biggest speed-up. Keep the 1 TB disk for pictures and backups.
- Check the disk's health once: `sudo apt install smartmontools`, then `sudo smartctl -a /dev/sda`. Replace the
  disk if it reports reallocated or pending sectors.

## Reaching it from anywhere
- Home internet usually has no fixed public address (and often carrier-grade NAT), so do not open router ports.
- Use **Tailscale** (free for personal use): it connects your devices directly and needs no port forwarding, even
  behind CGNAT ([Tailscale: homelab](https://tailscale.com/use-cases/homelab)). The laptop gets a private address
  like `100.x.y.z`, and you SSH to it from your PC or phone as if it were on your home network.
- Nothing on it is public. If the app ever needs a public web address from it, Cloudflare Tunnel is a separate step.

## Costs and risks
- Electricity: an idle laptop uses about 15 to 30 W, roughly 10 to 22 kWh a month, which is about ₹100 to ₹200 at
  home tariffs.
- One-off: UPS about ₹2,500 to ₹4,000, spike guard about ₹500, optional SSD about ₹1,500 to ₹2,500 (prices vary).
- It stops in a long power cut or when home internet is down. Nothing the app's users see depends on it.
- The keys go on it: the Supabase key (in a `.env`, mode 600) and, if Codex moves there, the ChatGPT login. Keep
  the laptop at home, use a disk password if possible, and never share its login.

## To do (when the owner starts)
- [ ] Back up anything on the laptop's Windows, then check it starts **with the battery removed** (charger only).
- [ ] Clean the fan; new thermal paste if it runs hot. Optional: fit a SATA SSD.
- [ ] Buy a spike guard and a small UPS (600 to 800 VA); put the laptop and the router on it.
- [ ] Make an Ubuntu Server 24.04 LTS USB stick; install with OpenSSH; set a strong password.
- [ ] BIOS: "restore on AC power loss" on; Ubuntu: lid switch ignored; `lm-sensors` and `smartmontools` checked.
- [ ] Install Tailscale on the laptop, the owner's PC and phone; SSH in over Tailscale with a key, then turn off
      password login.
- [ ] Copy the GPT editor there (docs/GPT_EDITOR.md) as a **second** place to run it, or move the heavy jobs
      (cut-outs, video). The owner signs Codex in there themself. Decide which machine runs each timer, so the two
      never run the same task.
- [ ] Watch a week of temperatures, power cuts and uptime before moving anything important off the Oracle VM.
