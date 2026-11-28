# g910-control

![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)
![Python](https://img.shields.io/badge/python-3-blue.svg)
![Platform: Arch Linux](https://img.shields.io/badge/platform-Arch%20Linux-1793d1.svg)
![G910: v1.19 stable](https://img.shields.io/badge/G910-v1.19%20stable-brightgreen.svg)

**Finally, real per-key RGB and macro control for the Logitech G910 Orion Spectrum on Linux — no Windows, no G HUB, no compromise.**

Logitech never shipped Linux support for this keyboard. G HUB is Windows-only, and every community tool that's tried to fill the gap has been old, abandoned, or half-working. `g910-control` talks to the keyboard directly over its real USB/HID protocol — not a workaround, not a guess — and gives you real per-key colour, animated lighting effects, and G-key macros, running natively as your own user.

![G910 Control with the Aurora effect running](docs/screenshots/g910-control-aurora.png)

| Your own colours | Fire | Ripple (reacts to typing) |
| --- | --- | --- |
| ![Static colours](docs/screenshots/g910-control-colours.png) | ![Fire effect](docs/screenshots/g910-control-fire.png) | ![Ripple effect](docs/screenshots/g910-control-ripple.png) |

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

- **App**: stable, tagged [`g910-v1.19`](https://github.com/grumpybollocks/g910-control/releases/latest).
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

## Installing

```
git clone https://github.com/grumpybollocks/g910-control.git
cd g910-control
./install-g910.sh
```

That's it — the script checks what's already on your system, installs
only what's missing (including `keyleds`, the one AUR dependency, via
`yay`/`paru` if you have either), sets up the background service, and
adds a desktop launcher.

Prefer a real Arch package instead (`makepkg -si`), or don't have
`git`? Both covered, step by step, in **[`INSTALL.md`](INSTALL.md)** —
along with the two things to run manually after a *package* install
specifically (pacman doesn't start services or replug hardware for
you), and how to verify it all actually worked.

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
  right-Shift) have **no individual LED at all** — not a driver
  limitation, a real hardware fact, found the only way it could be:
  by asking the device directly and it simply not answering for
  those six. They only ever get coloured as a side effect of a
  whole-board fill, never individually.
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
