#!/usr/bin/env python3
"""
Animated lighting effects for the G910. No Qt and no device access in
here: an Engine turns (config, time, key presses) into one colour per
key, and encode() turns colours into raw HID++ reports.

The macro daemon runs an Engine and writes its frames to the keyboard,
so effects keep going with the app closed. The app runs a second
Engine from the same config for its on-screen preview. Both are driven
by the wall clock and use hash-based "randomness", so the two always
show the same thing without talking to each other.

Config (written by the app, see CONFIG_FILE):
    {"kind": "aurora", "speed_pct": 100, "brightness_pct": 100,
     "colour": "8000ff", "target": "Whole Keyboard",
     "keys": [[name, block, x, y, "rrggbb"], ...]}
x/y are key centres in key widths; the last field is the key's own
static colour, which reactive effects draw on top of and which is put
back when the effect stops.
"""
import colorsys
import json
import math
import os
from pathlib import Path

import g910_backlight as bl

CONFIG_FILE = bl.DATA_DIR / "g910_effect.json"

# id -> (button label, tooltip, reacts to typing, uses the chosen colour, frames per second)
EFFECTS = {
    "breathing": ("Breathing", "Pulses your chosen colour in and out", False, True, 15),
    "cycle": ("Colour Cycle", "Everything slowly rotates through every hue", False, False, 10),
    "wave": ("Rainbow Wave", "A rainbow scrolling across the keyboard", False, False, 20),
    "aurora": ("Aurora", "Slow northern-lights ribbons of green, blue and violet", False, False, 15),
    "fire": ("Fire", "Flames rising from the bottom row", False, False, 20),
    "rain": ("Rain", "Drops of your chosen colour falling down the keys", False, True, 20),
    "twinkle": ("Twinkle", "Your own colours dimmed, with keys sparkling at random", False, False, 15),
    "ripple": ("Ripple", "Every key you press sends out a ring of colour", True, False, 25),
    "heat": ("Typing Heat", "Keys you type on glow in your chosen colour and cool down", True, True, 20),
}
LEGACY_NAMES = {k: v[0] for k, v in EFFECTS.items()}

# --- hardware addressing ------------------------------------------------

BLOCK_IDS = {"keys": 0x01, "gkeys": 0x04, "logo": 0x10}
LEDS_FEATURE_INDEX = 0x0f      # HID++ feature 0x8080 on the G910
KEYS_PER_REPORT = 14

# LED ids in block "keys" are plain USB HID keyboard usages.
KEY_IDS = {chr(ord("A") + i): 0x04 + i for i in range(26)}
KEY_IDS.update({str(i): 0x1d + i for i in range(1, 10)})
KEY_IDS.update({f"F{i}": 0x39 + i for i in range(1, 13)})
KEY_IDS.update({f"KP{i}": 0x58 + i for i in range(1, 10)})
KEY_IDS.update({
    "0": 0x27, "ENTER": 0x28, "ESC": 0x29, "BACKSPACE": 0x2a, "TAB": 0x2b, "SPACE": 0x2c,
    "MINUS": 0x2d, "EQUAL": 0x2e, "LBRACE": 0x2f, "RBRACE": 0x30, "BACKSLASH": 0x31,
    "SEMICOLON": 0x33, "APOSTROPHE": 0x34, "GRAVE": 0x35, "COMMA": 0x36, "DOT": 0x37,
    "SLASH": 0x38, "CAPSLOCK": 0x39, "SYSRQ": 0x46, "SCROLLLOCK": 0x47, "PAUSE": 0x48,
    "INSERT": 0x49, "HOME": 0x4a, "PAGEUP": 0x4b, "DELETE": 0x4c, "END": 0x4d,
    "PAGEDOWN": 0x4e, "RIGHT": 0x4f, "LEFT": 0x50, "DOWN": 0x51, "UP": 0x52,
    "NUMLOCK": 0x53, "KPSLASH": 0x54, "KPASTERISK": 0x55, "KPMINUS": 0x56, "KPPLUS": 0x57,
    "KPENTER": 0x58, "KP0": 0x62, "KPDOT": 0x63, "102ND": 0x64, "COMPOSE": 0x65,
    "LCTRL": 0xe0, "LSHIFT": 0xe1, "LALT": 0xe2, "LMETA": 0xe3,
    "RCTRL": 0xe4, "RSHIFT": 0xe5, "RALT": 0xe6, "RMETA": 0xe7,
})

_EVDEV_RENAMES = {
    "LCTRL": "LEFTCTRL", "LSHIFT": "LEFTSHIFT", "LALT": "LEFTALT", "LMETA": "LEFTMETA",
    "RCTRL": "RIGHTCTRL", "RSHIFT": "RIGHTSHIFT", "RALT": "RIGHTALT", "RMETA": "RIGHTMETA",
    "LBRACE": "LEFTBRACE", "RBRACE": "RIGHTBRACE",
}


def evdev_key_names():
    """{evdev key code: our key name}, for turning typing into presses."""
    from evdev import ecodes
    out = {}
    for name in KEY_IDS:
        code = getattr(ecodes, "KEY_" + _EVDEV_RENAMES.get(name, name), None)
        if code is not None:
            out[code] = name
    return out


def led_ids(block, name):
    """The ids the keyboard knows a key's LED by (usually one)."""
    if block == "keys":
        kid = KEY_IDS.get(name)
        # The backslash LED answers to 0x31 on ANSI boards and 0x32 on
        # ISO ones; the keyboard lists both, so light both.
        return (0x31, 0x32) if name == "BACKSLASH" else (kid,) if kid is not None else ()
    digits = "".join(ch for ch in name if ch.isdigit())  # G3 / x03 / LOGO1 / x01
    return (int(digits),) if digits else ()


def every_led():
    """[(block, key name)] for every LED the app can colour."""
    return ([("keys", n) for n in KEY_IDS] + [("gkeys", f"G{i}") for i in range(1, 10)]
            + [("logo", "LOGO1"), ("logo", "LOGO2")])


def block_of(name):
    """Which LED block one of the app's key names lives in."""
    if name.startswith("LOGO"):
        return "logo"
    if name[0] == "G" and name[1:].isdigit():
        return "gkeys"
    return "keys"


def encode(block, items):
    """items: [(led id, (r, g, b)), ...] -> list of 64-byte reports."""
    reports = []
    for i in range(0, len(items), KEYS_PER_REPORT):
        chunk = items[i:i + KEYS_PER_REPORT]
        body = b"".join(bytes((kid, *rgb)) for kid, rgb in chunk)
        head = bytes((0x12, 0xff, LEDS_FEATURE_INDEX, 0x3d, 0x00, BLOCK_IDS[block], 0x00, len(chunk)))
        reports.append((head + body).ljust(64, b"\0"))
    return reports


COMMIT = bytes((0x11, 0xff, LEDS_FEATURE_INDEX, 0x5d)).ljust(20, b"\0")


# --- config -------------------------------------------------------------

def load_config():
    """The saved effect, or None when no effect is on (or the file is bad)."""
    try:
        cfg = json.loads(CONFIG_FILE.read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(cfg, dict) or cfg.get("kind") not in EFFECTS or not cfg.get("keys"):
        return None
    return cfg


def save_config(cfg):
    """cfg=None turns effects off. Returns the file's new mtime_ns, which
    the daemon echoes back once it has acted on it."""
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_FILE.with_suffix(f".json.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(cfg if cfg else {"kind": None}))
    os.replace(tmp, CONFIG_FILE)
    return CONFIG_FILE.stat().st_mtime_ns


def state_file():
    return Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "g910_effect_state")


# --- maths --------------------------------------------------------------

def _noise(a, b):
    """Repeatable 0..1 'random' number from two integers."""
    n = (a * 374761393 + b * 668265263) & 0xffffffff
    n = ((n ^ (n >> 13)) * 1274126177) & 0xffffffff
    return ((n ^ (n >> 16)) & 0xffff) / 65535.0


def _smooth_noise(a, t):
    """_noise that glides between values instead of jumping."""
    n = math.floor(t)
    f = t - n
    f = f * f * (3 - 2 * f)
    return _noise(a, n) * (1 - f) + _noise(a, n + 1) * f


def _clamp(v):
    return 0.0 if v < 0 else 1.0 if v > 1 else v


def _mix(a, b, k):
    return (a[0] + (b[0] - a[0]) * k, a[1] + (b[1] - a[1]) * k, a[2] + (b[2] - a[2]) * k)


def _hex_rgb(text, default=(1.0, 1.0, 1.0)):
    text = (text or "").strip().lstrip("#")
    if len(text) != 6:
        return default
    try:
        return tuple(int(text[i:i + 2], 16) / 255 for i in (0, 2, 4))
    except ValueError:
        return default


class Engine:
    """One running effect. frame(now) -> [(r, g, b), ...] 0-255, in the
    same order as .names."""
    PRESS_MEMORY = 48        # presses kept for the reactive effects
    PRESS_LIFETIME = 8.0     # seconds

    def __init__(self, cfg):
        self.kind = cfg["kind"]
        self.fps = EFFECTS[self.kind][4]
        self.reactive = EFFECTS[self.kind][2]
        self.speed = max(0.05, cfg.get("speed_pct", 100) / 100)
        self.brightness = max(0.0, min(1.0, cfg.get("brightness_pct", 100) / 100))
        self.colour = _hex_rgb(cfg.get("colour"))
        keys = cfg["keys"]
        self.names = [k[0] for k in keys]
        self.blocks = [k[1] for k in keys]
        self.xs = [float(k[2]) for k in keys]
        self.ys = [float(k[3]) for k in keys]
        self.base = [_hex_rgb(k[4], (0.0, 0.0, 0.0)) for k in keys]
        self.index = {name: i for i, name in enumerate(self.names)}
        self.x0, self.x1 = min(self.xs), max(self.xs)
        self.y0, self.y1 = min(self.ys), max(self.ys)
        self.width = max(1.0, self.x1 - self.x0)
        self.height = max(1.0, self.y1 - self.y0)
        self.presses = []    # (key index, time)
        self._render = getattr(self, "_" + self.kind)

    def press(self, name, now):
        i = self.index.get(name)
        if i is not None:
            self.presses.append((i, now))
            del self.presses[:-self.PRESS_MEMORY]

    def frame(self, now):
        if self.presses and now - self.presses[0][1] > self.PRESS_LIFETIME:
            self.presses = [p for p in self.presses if now - p[1] <= self.PRESS_LIFETIME]
        k = 255 * self.brightness
        return [(int(_clamp(r) * k + 0.5), int(_clamp(g) * k + 0.5), int(_clamp(b) * k + 0.5))
                for r, g, b in self._render(now * self.speed, now)]

    def base_frame(self):
        return [(int(r * 255 + 0.5), int(g * 255 + 0.5), int(b * 255 + 0.5)) for r, g, b in self.base]

    # -- the effects: t is speed-scaled time, now is real time ----------
    def _breathing(self, t, now):
        level = 0.1 + 0.9 * (0.5 - 0.5 * math.cos(t * math.pi / 2))
        c = tuple(v * level for v in self.colour)
        return [c] * len(self.names)

    def _cycle(self, t, now):
        return [colorsys.hsv_to_rgb((t / 20) % 1.0, 1.0, 1.0)] * len(self.names)

    def _wave(self, t, now):
        return [colorsys.hsv_to_rgb(((x - self.x0) / self.width - t / 5) % 1.0, 1.0, 1.0) for x in self.xs]

    def _aurora(self, t, now):
        out = []
        for x, y in zip(self.xs, self.ys):
            hue = 0.52 + 0.17 * math.sin(x * 0.23 + t * 0.45) + 0.11 * math.sin(y * 0.9 - t * 0.31 + x * 0.08)
            glow = 0.5 + 0.5 * math.sin(x * 0.42 - t * 0.7 + 1.7 * math.sin(y * 0.8 + t * 0.21))
            out.append(colorsys.hsv_to_rgb(hue % 1.0, 1.0, 0.18 + 0.82 * glow * glow))
        return out

    def _fire(self, t, now):
        out = []
        for x, y in zip(self.xs, self.ys):
            up = (self.y1 - y) / self.height            # 0 at the bottom row, 1 at the top
            flick = _smooth_noise(int(x * 1.6) * 7 + int(y * 2) * 131, t * 7)
            sway = _smooth_noise(int(x * 0.6) + 977, t * 2.2)
            heat = 1.25 - up * (1.15 + 0.9 * sway) + (flick - 0.5) * 0.7
            heat = _clamp(heat)
            out.append((_clamp(heat * 2.4), _clamp(heat * 2.4 - 1.0) * 0.85, _clamp(heat * 2.4 - 2.0) * 0.5))
        return out

    def _rain(self, t, now):
        out = []
        span = self.height + 5.0
        for i, (x, y) in enumerate(zip(self.xs, self.ys)):
            col = int(x * 1.2)
            level = 0.04
            for layer in (0, 1):
                seed = col * 2 + layer
                pos = (t * (0.35 + 0.4 * _noise(seed, 5)) + _noise(seed, 9) * 7.0) % 1.0
                head = self.y0 - 1.0 + pos * span
                behind = head - y
                if 0.0 <= behind < 3.0:
                    level = max(level, (1.0 - behind / 3.0) ** 1.6)
            c = tuple(v * level for v in self.colour)
            out.append(_mix(c, (1.0, 1.0, 1.0), 0.6 * max(0.0, level - 0.85) / 0.15) if level > 0.85 else c)
        return out

    def _twinkle(self, t, now):
        out = []
        for i, base in enumerate(self.base):
            c = tuple(v * 0.22 for v in base)
            period = 1.8 + 1.6 * _noise(i, 3)
            local = t / period + _noise(i, 11)
            cycle = math.floor(local)
            if _noise(i, cycle + 100) < 0.3:
                spark = math.sin(math.pi * (local - cycle)) ** 2
                c = _mix(c, _mix(base, (1.0, 1.0, 1.0), 0.7), spark)
            out.append(c)
        return out

    def _ripple(self, t, now):
        out = [tuple(v * 0.3 for v in base) for base in self.base]
        for i, t0 in self.presses:
            age = (now - t0) * self.speed
            if age > 2.2:
                continue
            radius = age * 9.0
            fade = (1.0 - age / 2.2) ** 1.3
            colour = colorsys.hsv_to_rgb((t0 * 0.137) % 1.0, 1.0, 1.0)
            px, py = self.xs[i], self.ys[i]
            for j, (x, y) in enumerate(zip(self.xs, self.ys)):
                d = math.hypot(x - px, (y - py) * 1.15)
                ring = 1.0 - abs(d - radius) / 1.4
                if ring > 0.0:
                    out[j] = _mix(out[j], colour, _clamp(ring * fade * 1.25))
        return out

    def _heat(self, t, now):
        heat = [0.0] * len(self.names)
        for i, t0 in self.presses:
            warm = 0.5 ** ((now - t0) * self.speed / 1.1)
            if warm < 0.02:
                continue
            px, py = self.xs[i], self.ys[i]
            for j, (x, y) in enumerate(zip(self.xs, self.ys)):
                d = math.hypot(x - px, y - py)
                if d < 1.7:
                    heat[j] += warm * (1.0 if j == i else 0.4 * (1.0 - d / 1.7))
        out = []
        for base, h in zip(self.base, heat):
            c = tuple(v * 0.35 for v in base)
            if h > 0.0:
                c = _mix(c, self.colour, _clamp(h * 1.4))
                if h > 0.9:
                    c = _mix(c, (1.0, 1.0, 1.0), _clamp((h - 0.9) * 0.8))
            out.append(c)
        return out
