# g910-control

![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3-blue.svg)
![Platform: Arch Linux](https://img.shields.io/badge/platform-Arch%20Linux-1793d1.svg)
![G910: v1.24 stable](https://img.shields.io/badge/G910-v1.24%20stable-brightgreen.svg)

**Finally, real per-key RGB and macro control for the Logitech G910 Orion Spectrum on Linux — no Windows, no G HUB, no compromise.**

Logitech never shipped Linux support for this keyboard. G HUB is Windows-only, and every community tool that's tried to fill the gap has been old, abandoned, or half-working. `g910-control` talks to the keyboard directly over its real USB/HID protocol — not a workaround, not a guess — and gives you real per-key colour, animated lighting effects, and G-key macros, running natively as your own user.

![G910 Control with the Aurora effect running](docs/screenshots/g910-control-aurora.png)

| Your own colours | Fire | Ripple (reacts to typing) |
| --- | --- | --- |
| ![Static colours](docs/screenshots/g910-control-colours.png) | ![Fire effect](docs/screenshots/g910-control-fire.png) | ![Ripple effect](docs/screenshots/g910-control-ripple.png) |

## Install

**You need:**

- An Arch-based Linux: Arch, Manjaro, EndeavourOS or CachyOS.
- A Logitech G910 Orion Spectrum (USB ID `046d:c335`; check with `lsusb`).
- `sudo`, and an AUR helper (`yay` or `paru`) for one dependency, `keyleds`.

**Three commands:**

```
git clone https://github.com/grumpybollocks/g910-control.git
cd g910-control
./install-g910.sh
```

The script shows what is already on your system, installs only what is
missing, starts the background service and adds **G910 Control** to
your app menu and desktop. Open it from there.

**Check it worked:**

```
keyledsctl list                              # shows the G910 (046d:c335)
systemctl --user status g910-control.service # says "active"
```

**If macros do not type, or Lock Mouse finds no mouse:** add yourself
to the `input` group, then log out and back in:

```
sudo usermod -aG input "$USER"
```

**Update:** `git pull`, then run `./install-g910.sh` again.

**Remove:** see [`INSTALL.md`](INSTALL.md#removing-it). Your colours,
profiles and macros live in `~/.local/share/g910-control/`.

No `git`, or prefer a real Arch package (`makepkg -si`)? Both are in
**[`INSTALL.md`](INSTALL.md)**.

## Why you'd want this

- **Every key, any colour.** Click a key on the on-screen keyboard to colour it directly, drag-select a whole area at once, or bulk-colour a named zone (Logo, G-Keys, F-row, Numpad, Nav Cluster, Main Board) from the sidebar in one click.
- **A colour picker that doesn't fight you.** 15 named presets plus a hex field with a live preview swatch, and an optional native Colour Picker button if you'd rather eyeball it than type a hex.
- **Random Colours**, one click: every key in the selected zone gets its own random colour.
- **Nine animated effects that keep running with the app closed.** Breathing, Colour Cycle, Rainbow Wave, Aurora, Fire, Rain and Twinkle, plus two that react to your typing: Ripple sends a ring of colour out from every key you press, and Typing Heat makes the keys you use glow and cool down. They run in the background service, so they come back after a login, a suspend or a replug, and Stop puts your own colours back exactly. Each effect's button is a tiny live preview of it.
- **G-keys that actually do something.** Record and play back macros across three switchable M1/M2/M3 profiles, with M1/M2/M3/MR rendered as real clickable parts of the keyboard, not just labels bolted on the side.
- **Clean it without unplugging it.** *Lock Keyboard* turns every key off, G-keys and media keys included, and lights the whole board white so the dirt shows, until you click again. *Lock Mouse* freezes the mouse until you press Ctrl+Alt+M, and *Lock Mouse for 1 Minute* unlocks by itself. The hotkey works even with the keyboard locked, and closing the app always unlocks everything, so you can't lock yourself out.
- **Everything on one screen.** The keyboard on top, then Colours, Effects, Profiles and Cleaning as cards, with live status chips for the keyboard, the background service, the running effect and any lock.
- **Save as many full lighting setups as you want**, and jump back to any of them instantly — including whichever animated effect was running, not just a frozen colour.
- **Set it up once, forget it's there.** Runs as a lightweight systemd `--user` service — starts itself at login, survives reboots, replugs, and kernel updates without you touching it again.
- **Works on your G910, not just the one it was built on.** Device paths are discovered at runtime from the actual hardware ID, never hardcoded to one physical unit.

## Status

- **App**: stable, tagged [`g910-v1.24`](https://github.com/grumpybollocks/g910-control/releases/latest).
- **Download**: see [Releases](https://github.com/grumpybollocks/g910-control/releases)
  for every tagged version and its notes.
- **AUR**: packaged (`packaging/g910-control/`), builds and installs
  cleanly via `makepkg`/`pacman` against this repo's own real tag
  archive with a verified `sha256sum` — **not yet actually submitted
  to the AUR itself**. Not a readiness problem on this package's side:
  the AUR closed new account registration mid-2026 after a large
  supply-chain malware incident and hadn't reopened it as of this
  writing. Build it locally from here in the meantime — see
  [`INSTALL.md`](INSTALL.md).
- This repo is G910-only, on purpose. If you're looking for the
  companion Logitech **G510s** app (LCD screen, backlight, macros) —
  different keyboard, different codebase, developed and released
  separately.

## How it talks to the keyboard

Via `keyledsctl`/`libkeyleds.so` over the G910's real HID++ 2.0
protocol — reverse-engineered against the actual device, not assumed
from documentation that doesn't exist for this exact model. The
macro-playback side runs as a small systemd `--user` service so
recorded macros keep firing even with the GUI closed.

## The cheeky bits

A few things that turned up along the way, because real hardware is
always quirkier than the docs — when there are any docs at all:

- Six keys on this keyboard (Win, Alt, AltGr, Menu, right-Ctrl,
  right-Shift) never show up when you ask the keyboard for its key
  list, and were long believed to have no LED of their own. They do:
  the list is simply cut off six entries short. Each one was written
  a different colour and read back correctly, so they are now
  coloured one by one like every other key.
- There is no official documentation for this keyboard's lighting
  protocol. None. Every "how does this actually work" answer in this
  project came from watching real HID++ 2.0 traffic, not a spec sheet.
- Building the animated effects surfaced a genuinely fun hardware
  quirk: asking the keyboard to *read* its own current colours while
  something else is *writing* new ones at the same time doesn't queue
  up politely — it just corrupts the response. Real protocol-level
  rock-paper-scissors, not a software bug to patch around.

## Privacy

Ripple and Typing Heat need to know which keys you press. While one of
them is running, the background service reads key presses from the
keyboard to light them, and nothing else: nothing is stored, logged or
sent anywhere. With any other effect, or none, it does not read your
typing at all.

## Keys showing the wrong colour?

Some LEDs fail with age or after liquid damage. [docs/LED_FAULTS.md](docs/LED_FAULTS.md)
has a three-colour test to find out which, a check that it isn't
software, and presets that hide the faulty keys.

## License

[MIT](LICENSE).
