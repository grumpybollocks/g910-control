#!/usr/bin/env python3
"""
G910 Control App -- canvas-based rearchitecture. Single unified view,
NOT tabbed (Backlight/G-Keys/Profiles started as separate tabs, all
three were merged into one view over several rounds of UI work -- see
G910_CANVAS_PLAN.md for that history).

MainView: real per-key geometry canvas (g910_canvas.KeyboardCanvas) +
a Color Mode sidebar for bulk zone coloring on the left, a G-Key
Macros strip under the canvas, and a Profiles panel on the right.
Selecting a zone in the sidebar highlights those keys on the canvas;
applying a color previews it there too, not just on the real hardware.

Brightness: this keyboard's LED protocol has no separate hardware
brightness call (block "keys"'s feature functions are just
get/set-per-key-color, get/set-block-color, commit -- confirmed by
reading feature_leds.c directly, see G910_README.md). So brightness
here means what it means for any RGB device without one: scale the
chosen color's R/G/B by the brightness percentage before sending.

G-Key Macros panel: a compact strip under the canvas. Macro record/
playback for G1-G9, switchable via M1/M2/M3 profiles -- ports
g510_app.py's proven RecorderThread/MacroRecordDialog pattern almost
verbatim. Recording device confirmed empirically this session (not
assumed): /dev/input/event2, stable by-id path below, is the one that
actually fires during real typing (event3 fires nothing -- tested live
by listening on both while the user typed). MR is NOT a 4th profile
here (per the user's earlier explicit decision: it's a literal
macro-record toggle, a separate feature for the future macro daemon,
not a GUI profile selector).
"""
import fcntl
import subprocess
import time
import os
import sys
import random
import select
from pathlib import Path

from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QGridLayout, QPushButton, QLabel, QSlider,
    QDialog, QLineEdit, QMessageBox, QInputDialog, QFrame, QScrollArea,
    QColorDialog, QSizePolicy, QCheckBox,
)
from PyQt5.QtCore import Qt, QThread, pyqtSignal, QTimer
from PyQt5.QtCore import QRectF
from PyQt5.QtGui import QColor, QIcon, QPainter, QPen
import evdev
from evdev import ecodes

import g910_backlight as bl
from g910_canvas import KeyboardCanvas, ZONE_KEYS, PRESET_COLORS, ALL_CELLS

from g910_macro_daemon import MACROS_FILE, load_macros, save_macro, clear_macro, clean_sequence
from g910_macro_daemon import cleaning_lock_path
import g910_effects as fx

VERSION = "1.24"   # shown by the info button; bump with pkgver in the PKGBUILD
WHOLE_KEYBOARD = "Whole Keyboard"


def _find_g910_event_device():
    """Match the G910's base HID interface by vendor/product ID
    (046d:c335) + physical interface number, not by-id's embedded
    per-unit USB serial -- confirmed via `udevadm info` that this
    serial is per-unit, not a fixed model string, so it would never
    match a different person's G910. Interface 0
    (phys ends "/input0") is confirmed empirically (this session, by
    listening on both interfaces while actually typing) to be the one
    that fires real keypress events; interface 1 fires nothing. Returns
    None (rather than raising) if no G910 is attached -- the app can
    still open without one, only macro recording actually needs it.
    Each device is opened defensively: a permission error or a device
    disappearing mid-enumeration (real races on a real desktop, not
    hypothetical) skips that one device instead of crashing the whole
    app at import time -- this function touches every input device on
    the system, unlike the old hardcoded string it replaced, which
    never opened anything until actual use.
    """
    for path in evdev.list_devices():
        try:
            dev = evdev.InputDevice(path)
        except OSError:
            continue
        match = (dev.info.vendor, dev.info.product) == (0x046D, 0xC335) and dev.phys.endswith("input0")
        dev.close()
        if match:
            return path
    return None


MAIN_KEYBOARD_DEVICE = _find_g910_event_device()

STYLESHEET = """
QWidget {
    background-color: #0e0f13;
    color: #e6e8ec;
    font-family: "Inter", "Noto Sans", sans-serif;
    font-size: 13px;
}
QToolTip {
    background-color: #23262d;
    color: #e6e8ec;
    border: 1px solid #3a3f4a;
    padding: 5px 7px;
}
QWidget#Card, QWidget#Hero {
    background-color: #16181d;
    border: 1px solid #23262d;
    border-radius: 12px;
}
QWidget#Card QWidget, QWidget#Hero QWidget {
    background-color: transparent;
}
QWidget#Card QDialog, QWidget#Hero QDialog, QDialog {
    background-color: #0e0f13;
}
QLabel { background-color: transparent; }
QLabel#AppTitle {
    font-size: 19px;
    font-weight: 700;
}
QLabel#AppSubtitle, QLabel#Status, QLabel#Hint {
    color: #8b909a;
    font-size: 11px;
}
QLabel#Title {
    color: #8b909a;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 1.5px;
    padding: 0 0 4px 0;
}
QLabel#Chip, QLabel#ChipOn, QLabel#ChipBad, QLabel#ChipAccent {
    background-color: #16181d;
    border: 1px solid #23262d;
    border-radius: 11px;
    padding: 3px 10px;
    font-size: 11px;
    color: #8b909a;
}
QLabel#ChipOn { color: #4ade80; border-color: #1f4a30; }
QLabel#ChipBad { color: #f87171; border-color: #5a2326; }
QLabel#ChipAccent { color: #c4b5fd; border-color: #40327a; }
QLabel#StatusBar {
    color: #aab0bb;
    font-size: 12px;
    padding: 2px 4px;
}
QWidget#Card QPushButton, QWidget#Hero QPushButton, QDialog QPushButton, QPushButton {
    background-color: #1e2128;
    border: 1px solid #2c3038;
    border-radius: 8px;
    padding: 6px 10px;
}
QWidget#Card QPushButton:hover, QWidget#Hero QPushButton:hover, QPushButton:hover {
    background-color: #272b33;
    border-color: #3a3f4a;
}
QWidget#Card QPushButton:checked, QWidget#Hero QPushButton:checked, QPushButton:checked {
    background-color: #7c5cff;
    border-color: #9d85ff;
    color: white;
}
QWidget#Card QPushButton#Primary, QPushButton#Primary {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7c5cff, stop:1 #22b8ee);
    border: none;
    color: white;
    font-weight: 600;
    padding: 8px 12px;
}
QWidget#Card QPushButton#Primary:hover, QPushButton#Primary:hover {
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #8d70ff, stop:1 #45c8f5);
}
QWidget#Card QPushButton#Danger, QWidget#Card QPushButton#LockOn, QPushButton#Danger, QPushButton#LockOn {
    background-color: #e5484d;
    border-color: #f2777b;
    color: white;
    font-weight: 600;
}
QWidget#Card QPushButton#Danger:hover, QPushButton#Danger:hover { background-color: #ee5a5f; }
QWidget#Card QPushButton:disabled, QPushButton:disabled, QWidget#Card QPushButton#Danger:disabled {
    background-color: #1a1d23;
    border-color: #23262d;
    color: #555a64;
}
QWidget#Card QPushButton#Quiet, QPushButton#Quiet {
    background-color: transparent;
    border-color: transparent;
    color: #8b909a;
    padding: 4px 6px;
}
QWidget#Card QPushButton#Quiet:hover, QPushButton#Quiet:hover {
    color: #f87171;
    background-color: #272b33;
}
QWidget#ProfileRow {
    background-color: #1a1d23;
    border: 1px solid #23262d;
    border-radius: 8px;
}
QFrame#Separator { background-color: #23262d; border: none; max-width: 1px; min-width: 1px; }
QFrame#HSeparator { background-color: #23262d; border: none; max-height: 1px; min-height: 1px; }
QSlider::groove:horizontal {
    height: 4px;
    background: #2c3038;
    border-radius: 2px;
}
QSlider::sub-page:horizontal {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7c5cff, stop:1 #22b8ee);
    border-radius: 2px;
}
QSlider::handle:horizontal {
    background: #ffffff;
    width: 14px;
    margin: -5px 0;
    border-radius: 7px;
}
QLineEdit {
    background-color: #0e0f13;
    border: 1px solid #2c3038;
    border-radius: 8px;
    padding: 6px 8px;
    selection-background-color: #7c5cff;
}
QLineEdit:focus { border-color: #7c5cff; }
QCheckBox { spacing: 7px; background-color: transparent; }
QCheckBox::indicator {
    width: 15px; height: 15px;
    border: 1px solid #3a3f4a;
    border-radius: 4px;
    background-color: #0e0f13;
}
QCheckBox::indicator:checked { background-color: #7c5cff; border-color: #9d85ff; }
QScrollArea { border: none; background-color: transparent; }
QScrollBar:vertical { background: #16181d; width: 8px; margin: 0; border: none; }
QScrollBar::handle:vertical { background: #3a3f4a; border-radius: 4px; min-height: 24px; }
QScrollBar::handle:vertical:hover { background: #7c5cff; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: #16181d; }
"""


def scale_color(color, brightness_pct):
    factor = brightness_pct / 100.0
    r = max(0, min(255, round(color.red() * factor)))
    g = max(0, min(255, round(color.green() * factor)))
    b = max(0, min(255, round(color.blue() * factor)))
    return QColor(r, g, b)


# --- Animated effects (Breathing / Colour Cycle / Rainbow Wave) -------

class EffectTile(QPushButton):
    """An effect button that shows what the effect looks like: a tiny
    keyboard running the real effect code. Animated while hovered or
    switched on, a still frame otherwise."""
    COLS, ROWS = 12, 3

    def __init__(self, kind, label):
        super().__init__()
        self.kind = kind
        self.label = label
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(58)
        self.setMinimumWidth(96)
        self.colour = "8b5cf6"
        self._hover = False
        self._engine = None
        self._still = 1002.0   # a moment when every effect has something to show

    def set_colour(self, hexcolour):
        if hexcolour != self.colour:
            self.colour = hexcolour
            self._engine = None
            self.update()

    def animated(self):
        return self._hover or self.isChecked()

    def enterEvent(self, event):
        self._hover = True
        self.update()

    def leaveEvent(self, event):
        self._hover = False
        self.update()

    def _frame(self):
        if self._engine is None:
            base = ("3b1fd1", "1f6fd1", "1fa5d1")
            keys = [[f"k{r}_{c}", "keys", c + 0.5, r + 0.5, base[r]]
                    for r in range(self.ROWS) for c in range(self.COLS)]
            self._engine = fx.Engine({"kind": self.kind, "keys": keys, "colour": self.colour})
        now = time.time() if self.animated() else self._still
        engine = self._engine
        if engine.reactive:  # pretend someone is typing
            beat = int(now / 0.55)
            engine.presses = [(int(fx._noise(beat - n, 7) * len(engine.names)), (beat - n) * 0.55)
                              for n in range(4)]
        return engine.frame(now)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        on = self.isChecked()
        frame = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        painter.setPen(QPen(QColor("#9d85ff" if on else "#3a3f4a" if self._hover else "#2c3038"), 2 if on else 1))
        painter.setBrush(QColor("#221d3a" if on else "#272b33" if self._hover else "#1e2128"))
        painter.drawRoundedRect(frame, 9, 9)

        pad, gap = 8, 2
        strip_h = 24
        cell_w = (self.width() - 2 * pad - gap * (self.COLS - 1)) / self.COLS
        cell_h = (strip_h - gap * (self.ROWS - 1)) / self.ROWS
        painter.setPen(Qt.NoPen)
        for i, (r, g, b) in enumerate(self._frame()):
            row, col = divmod(i, self.COLS)
            painter.setBrush(QColor(r, g, b))
            painter.drawRoundedRect(QRectF(pad + col * (cell_w + gap), 7 + row * (cell_h + gap), cell_w, cell_h), 1.5, 1.5)

        font = painter.font()
        font.setPointSizeF(8.5)
        font.setBold(on)
        painter.setFont(font)
        painter.setPen(QColor("#ffffff" if on else "#c9cdd4"))
        painter.drawText(QRectF(0, 7 + strip_h + 2, self.width(), self.height() - strip_h - 11),
                         Qt.AlignCenter, self.label)


def _card(title=None):
    """A titled panel: returns (widget, its QVBoxLayout)."""
    card = QWidget()
    card.setObjectName("Card")
    card.setAttribute(Qt.WA_StyledBackground, True)
    layout = QVBoxLayout(card)
    layout.setContentsMargins(14, 12, 14, 14)
    layout.setSpacing(6)
    if title:
        label = QLabel(title.upper())
        label.setObjectName("Title")
        layout.addWidget(label)
    return card, layout


# --- Color Mode sidebar (left side of MainView) -----------------------

class ColorModeSidebar(QWidget):
    """Select a zone, set brightness, pick a color, Apply it to that
    whole zone at once. Selecting a zone highlights it on the canvas
    (including inert non-colorable keys, for visual completeness); a
    successful apply previews the (brightness-scaled) color there too."""
    def __init__(self, canvas, status_label):
        super().__init__()
        self.canvas = canvas
        self.status_label = status_label
        self.current_target = "Logo"
        self.brightness_pct = 100
        self.effect_cfg = None       # the effect the daemon is running, or None
        self.effect_engine = None    # same effect, computed here for the preview
        self.effect_kbd = []         # keyboard, read for the reactive effects' preview
        self.effect_speed_pct = 100
        self._effect_mtime = self._config_mtime()   # the effect config this window last saw

        outer = QHBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(12)
        self.setLayout(outer)

        # ---- Colours ----------------------------------------------
        colours_card, layout = _card("Colours")
        colours_card.setFixedWidth(318)
        self.target_buttons = {}
        zone_grid = QGridLayout()
        zone_grid.setSpacing(5)
        for i, name in enumerate(ZONE_KEYS):
            btn = QPushButton(name)
            btn.setCheckable(True)
            btn.setToolTip(f"Select the {name} keys. Colours and zone-only effects apply to them.")
            btn.clicked.connect(lambda _, n=name: self.select_target(n))
            zone_grid.addWidget(btn, i // 3, i % 3)
            self.target_buttons[name] = btn
        layout.addLayout(zone_grid)
        self.target_buttons[self.current_target].setChecked(True)
        self.canvas.select_keys(ZONE_KEYS[self.current_target])

        layout.addSpacing(4)
        bright_row = QHBoxLayout()
        bright_row.addWidget(QLabel("Brightness"))
        self.brightness_slider = QSlider(Qt.Horizontal)
        self.brightness_slider.setRange(1, 100)
        self.brightness_slider.setValue(100)
        self.brightness_slider.valueChanged.connect(self.on_brightness_changed)
        bright_row.addWidget(self.brightness_slider, 1)
        self.bright_value_label = QLabel("100%")
        self.bright_value_label.setFixedWidth(38)
        self.bright_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        bright_row.addWidget(self.bright_value_label)
        layout.addLayout(bright_row)

        layout.addSpacing(4)
        hex_row = QHBoxLayout()
        hex_row.setSpacing(6)
        self.preview_swatch = QPushButton()
        self.preview_swatch.setFixedSize(32, 32)
        self.preview_swatch.setCursor(Qt.PointingHandCursor)
        self.preview_swatch.setToolTip("Open the colour picker")
        self.preview_swatch.clicked.connect(self.on_pick_color)
        self._set_preview_style(QColor(124, 92, 255))
        hex_row.addWidget(self.preview_swatch)
        self.hex_edit = QLineEdit()
        self.hex_edit.setPlaceholderText("hex, e.g. 8000ff")
        self.hex_edit.setMaxLength(7)
        self.hex_edit.returnPressed.connect(self.on_apply_hex)
        self.hex_edit.textChanged.connect(self.on_hex_text_changed)
        hex_row.addWidget(self.hex_edit, 1)
        hex_apply_btn = QPushButton("Apply")
        hex_apply_btn.setObjectName("Primary")
        hex_apply_btn.setToolTip("Colour the selected zone")
        hex_apply_btn.clicked.connect(self.on_apply_hex)
        hex_row.addWidget(hex_apply_btn)
        layout.addLayout(hex_row)

        layout.addSpacing(4)
        swatch_grid = QGridLayout()
        swatch_grid.setSpacing(5)
        for i, (name, rgb) in enumerate(PRESET_COLORS.items()):
            btn = QPushButton()
            btn.setToolTip(name)
            btn.setFixedSize(30, 24)
            btn.setCursor(Qt.PointingHandCursor)
            hexval = "#%02x%02x%02x" % rgb
            btn.setStyleSheet(f"QPushButton {{ background-color: {hexval}; border: 1px solid #2c3038; border-radius: 6px; }}"
                              f"QPushButton:hover {{ border: 2px solid #ffffff; }}")
            btn.clicked.connect(lambda _, c=QColor(*rgb): self._apply_color(c))
            swatch_grid.addWidget(btn, i // 8, i % 8)
        rainbow_btn = QPushButton()
        rainbow_btn.setFixedSize(30, 24)
        rainbow_btn.setCursor(Qt.PointingHandCursor)
        rainbow_btn.setToolTip("Random: gives every key in the selected zone its own random colour")
        rainbow_btn.setStyleSheet(
            "QPushButton { border: 1px solid #2c3038; border-radius: 6px; background-color: "
            "qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #ff3b3b, stop:0.25 #ffd23b, stop:0.5 #3bff6f, "
            "stop:0.75 #3bb8ff, stop:1 #b03bff); } QPushButton:hover { border: 2px solid #ffffff; }")
        rainbow_btn.clicked.connect(self.on_apply_rainbow)
        swatch_grid.addWidget(rainbow_btn, len(PRESET_COLORS) // 8, len(PRESET_COLORS) % 8)
        layout.addLayout(swatch_grid)
        hint = QLabel("Click a key or drag across keys to colour them one by one. "
                      "Right-click a key to correct a faulty LED.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        layout.addStretch()
        outer.addWidget(colours_card)

        # ---- Effects ----------------------------------------------
        effects_card, elayout = _card("Effects")
        effects_card.setFixedWidth(352)
        self.effect_buttons = {}
        grid = QGridLayout()
        grid.setSpacing(6)
        for i, (kind, (label, tip, reactive, uses_colour, _fps)) in enumerate(fx.EFFECTS.items()):
            btn = EffectTile(kind, label)
            btn.setToolTip(tip + ("\nUses the colour in the hex field." if uses_colour else "")
                           + ("\nReacts to your typing." if reactive else ""))
            btn.clicked.connect(lambda _, k=kind: self._toggle_effect(k))
            grid.addWidget(btn, i // 3, i % 3)
            self.effect_buttons[kind] = btn
        elayout.addLayout(grid)
        elayout.addSpacing(4)

        speed_row = QHBoxLayout()
        speed_row.addWidget(QLabel("Speed"))
        self.speed_slider = QSlider(Qt.Horizontal)
        self.speed_slider.setRange(20, 300)
        self.speed_slider.setValue(100)
        self.speed_slider.setToolTip("Changes pace live if an effect is already running")
        self.speed_slider.valueChanged.connect(self.on_speed_changed)
        speed_row.addWidget(self.speed_slider, 1)
        self.speed_value_label = QLabel("100%")
        self.speed_value_label.setFixedWidth(38)
        self.speed_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        speed_row.addWidget(self.speed_value_label)
        elayout.addLayout(speed_row)
        self._speed_timer = QTimer(self)
        self._speed_timer.setSingleShot(True)
        self._speed_timer.setInterval(150)
        self._speed_timer.timeout.connect(self._restart_effect)

        bottom = QHBoxLayout()
        self.zone_only_box = QCheckBox("Selected zone only")
        self.zone_only_box.setToolTip("Off: the effect covers the whole keyboard.\n"
                                      "On: only the zone picked under Colours.")
        bottom.addWidget(self.zone_only_box)
        bottom.addStretch()
        self.stop_effect_btn = QPushButton("Stop")
        self.stop_effect_btn.setObjectName("Danger")
        self.stop_effect_btn.setToolTip("Stops the effect and puts your own colours back")
        self.stop_effect_btn.clicked.connect(self._stop_effect)
        self.stop_effect_btn.setEnabled(False)
        bottom.addWidget(self.stop_effect_btn)
        elayout.addLayout(bottom)
        note = QLabel("Effects keep running after you close the app.")
        note.setObjectName("Hint")
        elayout.addWidget(note)
        elayout.addStretch()
        outer.addWidget(effects_card)

        self.effect_timer = QTimer(self)
        self.effect_timer.timeout.connect(self._effect_preview_tick)
        self.tile_timer = QTimer(self)   # animates hovered / running effect tiles
        self.tile_timer.timeout.connect(self._tick_tiles)
        self.tile_timer.start(90)
        QTimer.singleShot(0, self._adopt_running_effect)

    @staticmethod
    def _config_mtime():
        try:
            return fx.CONFIG_FILE.stat().st_mtime_ns
        except OSError:
            return 0

    def _save_effect(self, cfg):
        self._effect_mtime = fx.save_config(cfg)
        return self._effect_mtime

    def sync_external_effect(self):
        """The effect was changed behind this window's back (a second
        window, or a hand edit): show what is really running."""
        mtime = self._config_mtime()
        if mtime == self._effect_mtime:
            return
        self._effect_mtime = mtime
        old, self.effect_cfg = self.effect_cfg, None
        if old:
            self._end_preview(old)
        self._adopt_running_effect()
        if self.effect_cfg is None and old:
            self.status_label.setText("Effect stopped.")

    def _tick_tiles(self):
        if not self.isVisible():
            return
        for tile in self.effect_buttons.values():
            if tile.animated():
                tile.update()

    def _toggle_effect(self, kind):
        """Clicking the running effect's tile again switches it off."""
        if self.effect_cfg is not None and self.effect_cfg["kind"] == kind:
            self._stop_effect()
        else:
            self._start_effect(kind)

    def on_brightness_changed(self, value):
        self.brightness_pct = value
        self.canvas.brightness_pct = value  # per-key colours follow the same slider
        self.bright_value_label.setText(f"{value}%")
        if self.effect_cfg is not None:
            self._speed_timer.start()  # a running effect picks the new brightness up

    def select_target(self, name):
        self.current_target = name
        for n, btn in self.target_buttons.items():
            btn.setChecked(n == name)
        self.canvas.select_keys(ZONE_KEYS[name])

    def sync_target(self, name):
        """Called when the CANVAS itself is clicked (a key/cluster),
        to keep this list in sync with it -- unlike select_target, this
        must NOT touch the canvas's own selection state. The canvas
        already owns that from the very click that triggered this (its
        own click-to-color-picker flow), so calling select_keys() here
        would stomp the single-key selection with the whole zone and
        make a plain click on one key recolor the entire zone instead."""
        if name not in self.target_buttons:
            return
        self.current_target = name
        for n, btn in self.target_buttons.items():
            btn.setChecked(n == name)

    def on_apply_hex(self):
        """Exact-value path -- kept alongside the swatches/gradient
        picker for anyone who already knows the hex they want, or
        wants to match a color exactly rather than eyeball it."""
        text = self.hex_edit.text().strip().lstrip("#")
        if len(text) != 6 or any(c not in "0123456789abcdefABCDEF" for c in text):
            self.status_label.setText("Invalid hex color -- use 6 hex digits, e.g. 8000ff")
            return
        self._apply_color(QColor(f"#{text}"))

    def on_hex_text_changed(self, text):
        """Live preview only -- no hardware call. Updates the small
        swatch next to the hex field as you type or as the Colour
        Picker fills it in, so you see what you're about to Apply
        before actually sending it. An invalid/partial hex just leaves
        the swatch showing whatever it last showed, rather than
        flashing to a default colour on every keystroke."""
        text = text.strip().lstrip("#")
        if len(text) == 6 and all(c in "0123456789abcdefABCDEF" for c in text):
            self._set_preview_style(QColor(f"#{text}"))

    def on_pick_color(self):
        """Qt's native colour picker -- fills the hex field, same as
        typing a value in by hand, but doesn't Apply it on its own.
        Starts from whatever's currently in the hex field (if valid)
        so re-opening the picker doesn't reset your starting point."""
        current = self.hex_edit.text().strip().lstrip("#")
        if len(current) == 6 and all(c in "0123456789abcdefABCDEF" for c in current):
            initial = QColor(f"#{current}")
        else:
            initial = QColor(255, 255, 255)
        color = QColorDialog.getColor(initial, self, "Pick a colour")
        if color.isValid():
            self.hex_edit.setText(color.name().lstrip("#"))

    def _set_preview_style(self, color):
        self.preview_swatch.setStyleSheet(
            f"QPushButton {{ background-color: {color.name()}; border: 1px solid #3a3f4a; border-radius: 8px; }}"
            f"QPushButton:hover {{ border: 2px solid #ffffff; }}")
        for tile in getattr(self, "effect_buttons", {}).values():
            tile.set_colour(color.name()[1:])

    def _apply_color(self, color):
        self._stop_effect()  # a static apply should win over a leftover animation, not fight it
        scaled = scale_color(color, self.brightness_pct)
        self._set_preview_style(scaled)
        hexcolor = scaled.name().lstrip("#")
        preview_keys = ZONE_KEYS[self.current_target]

        ok, err = self._apply_zone(self.current_target, hexcolor)
        if ok:
            self.status_label.setText(f"{self.current_target} set to #{hexcolor} ({self.brightness_pct}%)")
            self.canvas.set_colors(preview_keys, scaled)
        else:
            self.status_label.setText(f"FAILED: {err}")

    def _apply_zone(self, target, hexcolor):
        if target == "Logo":
            return bl.set_group_color("logo", hexcolor)
        if target == "G-Keys":
            return bl.set_group_color("gkeys", hexcolor)
        if target == "F1-F12":
            return bl.set_group_color("function_row", hexcolor)
        if target == "Numpad":
            return bl.set_group_color("numpad", hexcolor)
        if target == "Nav Cluster":
            return bl.set_group_color("nav_cluster", hexcolor)
        if target == "Main Board":
            return bl.set_main_board_color(hexcolor)
        return False, f"Unknown target: {target}"

    # Same block each target actually lives on, per _apply_zone above --
    # reused here so the rainbow apply calls the right keyledsctl block
    # without re-deriving it from the target name a second way.
    _TARGET_BLOCK = {
        "Logo": "logo", "G-Keys": "gkeys", "F1-F12": "keys",
        "Numpad": "keys", "Nav Cluster": "keys", "Main Board": "keys",
    }

    def on_apply_rainbow(self):
        """Gives every key in the selected zone its own random colour:
        a random hue at full saturation, so nothing comes out muddy."""
        self._stop_effect()
        target = self.current_target
        block = self._TARGET_BLOCK[target]
        wanted = ZONE_KEYS[target]
        ordered_keys = [c.key_name for c in ALL_CELLS if c.key_name in wanted]
        colours = [QColor.fromHsvF(random.random(), 1.0, self.brightness_pct / 100.0) for _ in ordered_keys]
        ok, err = bl._run_set_leds(block, [f"{bl._real_key_name(block, k)}={c.name()[1:]}"
                                           for k, c in zip(ordered_keys, colours)])
        if ok:
            self.canvas.set_colors_map(dict(zip(ordered_keys, colours)))
            self.status_label.setText(f"{target} set to random colours ({len(ordered_keys)} keys, {self.brightness_pct}%)")
        else:
            self.status_label.setText(f"FAILED: {err}")

    def _stop_effect(self):
        """Turns the running effect off and waits until the daemon has
        put the static colours back. Called by Stop and before anything
        that sets colours by hand or reads them from the keyboard, so
        an animation can never overwrite or corrupt it."""
        if self.effect_cfg is None:
            return
        cfg, self.effect_cfg = self.effect_cfg, None
        self._wait_daemon(self._save_effect(None))
        self._end_preview(cfg)
        self.status_label.setText("Effect stopped.")

    def _end_preview(self, cfg):
        self.effect_timer.stop()
        self._speed_timer.stop()
        self.effect_engine = None
        for dev in self.effect_kbd:
            try:
                dev.close()
            except OSError:
                pass
        self.effect_kbd = []
        for btn in self.effect_buttons.values():
            btn.setChecked(False)
        self.stop_effect_btn.setEnabled(False)
        if cfg:  # the canvas goes back to the static colours too
            for name, _block, _x, _y, hexc in cfg["keys"]:
                self.canvas._colors[name] = QColor(f"#{hexc}")
            self.canvas.update()

    @staticmethod
    def _wait_daemon(mtime_ns, timeout=1.5):
        """True once the daemon reports it has acted on the config
        written at mtime_ns."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                if fx.state_file().read_text().endswith(f"|{mtime_ns}"):
                    return True
            except OSError:
                pass
            time.sleep(0.02)
        return False

    def _effect_config(self, kind, target, base):
        zone = None if target == WHOLE_KEYBOARD else ZONE_KEYS[target]
        keys = []
        for c in ALL_CELLS:
            if not c.block or (zone is not None and c.key_name not in zone):
                continue
            q = self.canvas._colors.get(c.key_name)
            colour = base.get(c.key_name) or (q.name()[1:] if q is not None else "000000")
            keys.append([c.key_name, c.block, round(c.col + c.width / 2, 3), round(c.row + c.height / 2, 3), colour])
        text = self.hex_edit.text().strip().lstrip("#")
        valid = len(text) == 6 and all(ch in "0123456789abcdefABCDEF" for ch in text)
        return {"kind": kind, "target": target, "speed_pct": self.effect_speed_pct,
                "brightness_pct": self.brightness_pct, "colour": text.lower() if valid else "ffffff",
                "keys": keys}

    def _start_effect(self, kind, target=None):
        """Starts an effect on the whole keyboard, or on the selected
        zone when "Only the selected zone" is ticked. The daemon plays
        it; this window only previews it."""
        if target is None:
            target = self.current_target if self.zone_only_box.isChecked() else WHOLE_KEYBOARD
        old = self.effect_cfg
        if old:  # the canvas shows the static colours again before they are read below
            self._end_preview(old)
        cfg = self._effect_config(kind, target, {})
        self.effect_cfg = cfg
        if not self._wait_daemon(self._save_effect(cfg)):
            self.effect_cfg = None
            self._save_effect(None)
            self._end_preview(cfg)
            self.status_label.setText("Effects need the background service, and it is not answering. "
                                      "Start it with: systemctl --user start g910-control")
            return
        self._begin_preview(cfg)
        label = fx.EFFECTS[kind][0]
        where = "whole keyboard" if target == WHOLE_KEYBOARD else target
        self.status_label.setText(f"{label} running on the {where}. It keeps going when you close the app.")

    def _begin_preview(self, cfg):
        self.effect_engine = fx.Engine(cfg)
        for k, btn in self.effect_buttons.items():
            btn.setChecked(k == cfg["kind"])
        self.stop_effect_btn.setEnabled(True)
        if self.effect_engine.reactive:
            self._effect_key_names = fx.evdev_key_names()
            for path in evdev.list_devices():
                try:
                    dev = evdev.InputDevice(path)
                except OSError:
                    continue
                if (dev.info.vendor, dev.info.product) == (0x046D, 0xC335):
                    self.effect_kbd.append(dev)
                else:
                    dev.close()
        self.effect_timer.start(max(40, int(1000 / self.effect_engine.fps)))

    def _adopt_running_effect(self):
        """An effect started earlier is still playing on the keyboard:
        show it, and show the right static colours underneath it (the
        keyboard itself can only report the animation's current frame)."""
        cfg = fx.load_config()
        if not cfg:
            return
        try:
            fx.Engine(cfg)
        except (KeyError, ValueError, TypeError, IndexError):
            return  # unusable file: the daemon treats it as "no effect" too
        self.effect_cfg = cfg
        self.effect_speed_pct = cfg.get("speed_pct", 100)
        self.speed_slider.blockSignals(True)
        self.speed_slider.setValue(self.effect_speed_pct)
        self.speed_slider.blockSignals(False)
        self.speed_value_label.setText(f"{self.effect_speed_pct}%")
        self.zone_only_box.setChecked(cfg.get("target") in ZONE_KEYS)
        self._begin_preview(cfg)
        self.status_label.setText(f"{fx.EFFECTS[cfg['kind']][0]} is running.")

    def _restart_effect(self):
        """Same effect at the current speed. No flash: the daemon only
        restores keys an effect stops covering."""
        if self.effect_cfg is None:
            return
        cfg = dict(self.effect_cfg, speed_pct=self.effect_speed_pct, brightness_pct=self.brightness_pct)
        self.effect_cfg = cfg
        self._save_effect(cfg)
        presses = self.effect_engine.presses if self.effect_engine else []
        self.effect_engine = fx.Engine(cfg)
        self.effect_engine.presses = presses

    def on_speed_changed(self, value):
        self.effect_speed_pct = value
        self.speed_value_label.setText(f"{value}%")
        if self.effect_cfg is not None:
            self._speed_timer.start()  # once the slider settles

    def _effect_preview_tick(self):
        engine = self.effect_engine
        if engine is None or not self.isVisible():
            return
        now = time.time()
        for dev in list(self.effect_kbd):
            try:
                while True:
                    event = dev.read_one()
                    if event is None:
                        break
                    if event.type == ecodes.EV_KEY and event.value == 1 and event.code in self._effect_key_names:
                        engine.press(self._effect_key_names[event.code], now)
            except OSError:
                self.effect_kbd.remove(dev)
        colours = self.canvas._colors
        for name, (r, g, b) in zip(engine.names, engine.frame(now)):
            colours[name] = QColor(r, g, b)
        self.canvas.update()


def _vseparator():
    line = QFrame()
    line.setObjectName("Separator")
    line.setFrameShape(QFrame.VLine)
    return line


class MainView(QWidget):
    """The whole window: a header with live status chips, the keyboard
    with the G-key macro strip under it, then a row of cards (Colours,
    Effects, Profiles, Cleaning) and one status line for everything."""
    def __init__(self):
        super().__init__()
        outer = QVBoxLayout()
        outer.setContentsMargins(16, 12, 16, 10)
        outer.setSpacing(12)
        self.setLayout(outer)

        self.status_label = QLabel("Ready.")
        self.status_label.setObjectName("StatusBar")

        # ---- header ------------------------------------------------
        header = QHBoxLayout()
        header.setSpacing(8)
        title = QLabel("G910 Control")
        title.setObjectName("AppTitle")
        header.addWidget(title)
        subtitle = QLabel("Orion Spectrum lighting, macros and cleaning locks")
        subtitle.setObjectName("AppSubtitle")
        header.addWidget(subtitle, 0, Qt.AlignBottom)
        header.addStretch()
        self.chip_keyboard = QLabel()
        self.chip_service = QLabel()
        self.chip_effect = QLabel()
        self.chip_lock = QLabel()
        for chip in (self.chip_keyboard, self.chip_service, self.chip_effect, self.chip_lock):
            header.addWidget(chip)
        self.info_button = QPushButton("i")
        self.info_button.setFixedWidth(26)
        self.info_button.setToolTip("About G910 Control")
        self.info_button.clicked.connect(self.show_about)
        header.addWidget(self.info_button)
        outer.addLayout(header)

        # ---- keyboard + macros --------------------------------------
        hero = QWidget()
        hero.setObjectName("Hero")
        hero.setAttribute(Qt.WA_StyledBackground, True)
        hero_layout = QVBoxLayout(hero)
        hero_layout.setContentsMargins(12, 10, 12, 8)
        hero_layout.setSpacing(4)
        self.canvas = KeyboardCanvas()
        self.canvas.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        hero_layout.addWidget(self.canvas, 0, Qt.AlignHCenter)
        self.gkeys_panel = GKeysTab(self.canvas)
        hero_layout.addWidget(self.gkeys_panel, 0, Qt.AlignHCenter)
        outer.addWidget(hero)

        # ---- cards --------------------------------------------------
        cards = QHBoxLayout()
        cards.setSpacing(12)
        self.sidebar = ColorModeSidebar(self.canvas, self.status_label)
        cards.addWidget(self.sidebar)
        self.profiles_panel = ProfilesTab(self.canvas, self.sidebar, self.status_label)
        cards.addWidget(self.profiles_panel, 1)
        clean_card, clean_layout = _card("Cleaning")
        clean_card.setFixedWidth(232)
        self.lock_panel = LockPanel(self.status_label)
        clean_layout.addWidget(self.lock_panel)
        clean_layout.addStretch()
        cards.addWidget(clean_card)
        outer.addLayout(cards)
        outer.addWidget(self.status_label)

        sidebar = self.sidebar
        self.canvas.zone_clicked.connect(sidebar.sync_target)
        self.canvas.mkey_clicked.connect(self.on_mkey_clicked)
        self.canvas.color_applied.connect(sidebar._stop_effect)
        self.canvas.about_to_apply.connect(sidebar._stop_effect)
        self.canvas.key_fix_requested.connect(self.on_key_fix)
        self.canvas.apply_failed.connect(lambda err: self.status_label.setText(f"FAILED: {err}"))
        self.canvas.brightness_pct = sidebar.brightness_pct

        self._service_ok = None
        self._service_checked = 0.0
        self.chip_timer = QTimer(self)
        self.chip_timer.timeout.connect(self.refresh_chips)
        self.chip_timer.start(1000)
        self.refresh_chips()

    @staticmethod
    def _set_chip(chip, text, kind):
        name = {"on": "ChipOn", "bad": "ChipBad", "accent": "ChipAccent"}.get(kind, "Chip")
        if chip.text() != text:
            chip.setText(text)
        if chip.objectName() != name:
            chip.setObjectName(name)
            chip.style().unpolish(chip)
            chip.style().polish(chip)

    def refresh_chips(self):
        """Live state at a glance: is the keyboard there, is the
        background service up, what is running, what is locked."""
        keyboard = bool(bl.DEVICE) and os.path.exists(bl.DEVICE)
        self._set_chip(self.chip_keyboard, "Keyboard connected" if keyboard else "Keyboard not found",
                       "on" if keyboard else "bad")
        now = time.monotonic()
        if now - self._service_checked > 5.0:
            self._service_checked = now
            try:
                self._service_ok = subprocess.run(["pgrep", "-f", r"python[0-9.]* \S*g910_macro_daemon\.py"],
                                                  capture_output=True, timeout=2).returncode == 0
            except (OSError, subprocess.SubprocessError):
                self._service_ok = None
        if self._service_ok is not None:
            self._set_chip(self.chip_service, "Service running" if self._service_ok else "Service stopped",
                           "on" if self._service_ok else "bad")
            self.chip_service.setToolTip("" if self._service_ok else
                                         "Macros and effects need it: systemctl --user start g910-control")
        self.chip_service.setVisible(self._service_ok is not None)
        self.sidebar.sync_external_effect()
        cfg = self.sidebar.effect_cfg
        self._set_chip(self.chip_effect, f"Effect: {fx.EFFECTS[cfg['kind']][0]}" if cfg else "No effect",
                       "accent" if cfg else "")
        locks = [n for n, held in (("Keyboard", self.lock_panel.kbd_devs), ("Mouse", self.lock_panel.mouse_devs)) if held]
        self._set_chip(self.chip_lock, " + ".join(locks) + " locked" if locks else "", "bad")
        self.chip_lock.setVisible(bool(locks))

    def show_about(self):
        QMessageBox.about(self, "About G910 Control",
                          f"<b>G910 Control {VERSION}</b><br>"
                          "Lighting, macros and cleaning locks for the Logitech G910 Orion Spectrum.<br><br>"
                          "Free software, MIT licence.<br>"
                          '<a style="color:#9d85ff" href="https://github.com/grumpybollocks/g910-control">'
                          "github.com/grumpybollocks/g910-control</a>")

    def on_key_fix(self, key_name, label):
        self.sidebar._stop_effect()
        KeyFixDialog(key_name, label, self).exec_()

    def on_mkey_clicked(self, name):
        if name == "MR":
            # MR belongs to the daemon's quick-record now; lighting the LED
            # from here would look "armed" while the daemon is idle.
            self.gkeys_panel.status_label.setText(
                "MR records on the keyboard: press MR, then a G-key, type, MR to save")
            self.gkeys_panel._record_state = None  # next poll restores the label
        else:
            self.gkeys_panel.select_profile(name)


# --- G-Key Macros panel (embedded in MainView; ported from
# g510_app.py's proven pattern) --------------------------------------

class RecorderThread(QThread):
    """Captures real keystrokes from the main keyboard while recording,
    grabbing the device so they don't also leak into whatever window has
    focus. Emits the final ydotool-ready 'code:value code:value ...'
    string when stopped. Same pattern as g510_app.py's RecorderThread,
    just pointed at the G910's confirmed typing device."""
    finished_recording = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._stop = False
        self._events = []

    def stop(self):
        self._stop = True

    def run(self):
        # Looked up now, not at app start: the event node changes when
        # the keyboard is replugged, and a failure here used to kill the
        # thread and leave the dialog stuck on "Recording..." for good.
        try:
            dev = evdev.InputDevice(_find_g910_event_device() or MAIN_KEYBOARD_DEVICE)
            dev.grab()
        except (OSError, TypeError):
            self.finished_recording.emit("")
            return
        try:
            while not self._stop:
                r, _, _ = select.select([dev.fd], [], [], 0.1)
                if not r:
                    continue
                for event in dev.read():
                    if event.type == ecodes.EV_KEY:
                        self._events.append((event.code, event.value))
        except OSError:
            pass  # keyboard unplugged mid-recording: report what was caught so far
        finally:
            for release in (dev.ungrab, dev.close):
                try:
                    release()
                except OSError:
                    pass
        self.finished_recording.emit(clean_sequence(self._events))


class MacroRecordDialog(QDialog):
    def __init__(self, profile, gkey, parent=None):
        super().__init__(parent)
        self.profile = profile
        self.gkey = gkey
        self.recorder = None
        self.recorded_sequence = None

        self.setWindowTitle(f"{profile} / {gkey}")
        layout = QVBoxLayout()

        macros = load_macros()
        existing = macros.get(profile, {}).get(gkey)
        if isinstance(existing, dict) and existing.get("type") == "command":
            status_text = f"Currently runs: {existing.get('value', '')}"
        elif existing:
            status_text = "Currently assigned (recorded keystrokes)."
        else:
            status_text = "Nothing assigned yet."
        self.status_label = QLabel(status_text)
        layout.addWidget(self.status_label)

        self.record_btn = QPushButton("Record")
        self.record_btn.clicked.connect(self.toggle_recording)
        layout.addWidget(self.record_btn)

        btn_row = QHBoxLayout()
        self.save_btn = QPushButton("Save")
        self.save_btn.clicked.connect(self.on_save)
        # Deliberately NOT disabled when nothing's recorded -- a
        # disabled button that silently does nothing when clicked is
        # indistinguishable from a broken Save, confirmed as a real
        # confusing UX gap while testing this. on_save() below shows a
        # clear message instead when there's nothing to save.
        clear_btn = QPushButton("Clear")
        clear_btn.clicked.connect(self.on_clear)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btn_row.addWidget(self.save_btn)
        btn_row.addWidget(clear_btn)
        btn_row.addWidget(cancel_btn)
        layout.addLayout(btn_row)

        layout.addWidget(QLabel("<b>Or run a command instead:</b>"))
        cmd_row = QHBoxLayout()
        self.command_edit = QLineEdit()
        self.command_edit.setPlaceholderText("e.g. notify-send hello")
        if isinstance(existing, dict) and existing.get("type") == "command":
            self.command_edit.setText(existing.get("value", ""))
        save_cmd_btn = QPushButton("Save Command")
        save_cmd_btn.clicked.connect(self.on_save_command)
        cmd_row.addWidget(self.command_edit)
        cmd_row.addWidget(save_cmd_btn)
        layout.addLayout(cmd_row)

        self.setLayout(layout)

    def toggle_recording(self):
        if self.recorder is None:
            if MAIN_KEYBOARD_DEVICE is None and _find_g910_event_device() is None:
                self.status_label.setText("No G910 keyboard found -- is it plugged in?")
                return
            self.status_label.setText("Recording... press your key combo, then click Stop.")
            self.record_btn.setText("Stop")
            self.recorder = RecorderThread()
            self.recorder.finished_recording.connect(self.on_recorded)
            self.recorder.start()
        else:
            self.record_btn.setEnabled(False)
            self.status_label.setText("Stopping...")
            self.recorder.stop()

    def reject(self):
        if self.recorder is not None:
            self.recorder.stop()
            self.recorder.wait(2000)
        super().reject()

    def on_recorded(self, sequence):
        self.recorded_sequence = sequence
        if self.recorder is not None:
            self.recorder.wait()
        self.recorder = None
        self.record_btn.setText("Record")
        self.record_btn.setEnabled(True)
        if sequence:
            self.status_label.setText(f"Captured {len(sequence.split())} events. Click Save to keep it.")
        else:
            self.status_label.setText("Nothing was captured -- press a key while it says \"Recording...\", then Stop.")

    def on_save(self):
        if not self.recorded_sequence:
            QMessageBox.warning(
                self, "Nothing recorded",
                "No keys were captured. Click Record, press the key combo, then Stop before Save.",
            )
            return
        save_macro(self.profile, self.gkey, self.recorded_sequence, kind="keys")
        self.accept()

    def on_save_command(self):
        cmd = self.command_edit.text().strip()
        if cmd:
            save_macro(self.profile, self.gkey, cmd, kind="command")
        self.accept()

    def on_clear(self):
        clear_macro(self.profile, self.gkey)
        self.accept()


class KeyFixDialog(QDialog):
    """Per-key colour correction for an LED that no longer shows colours
    true (e.g. red glowing too strongly). Lights the WHOLE keyboard in a
    test colour so the key can be compared with its neighbours, and
    updates that one key live as the sliders move. The keyboard's
    previous colours are put back exactly on close."""
    TEST_COLOURS = (("White", "ffffff"), ("Purple", "a020f0"), ("Green", "00ff00"), ("Cyan", "00ffff"))

    def __init__(self, key_name, label, parent=None):
        super().__init__(parent)
        self.key_name = key_name
        self.setWindowTitle(f"Fix colour: {label}")
        self.test_hex = "ffffff"
        # The colours you chose (read back with any existing correction
        # undone), so closing can put them back with the NEW correction.
        self._saved = bl._get_block_colors("keys")
        gains = bl.load_key_fix().get(key_name, [100, 100, 100])

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(
            f"Make <b>{label}</b> match the keys around it.\n"
            "Lower a colour if this key shows too much of it."))
        test_row = QHBoxLayout()
        test_row.addWidget(QLabel("Test with:"))
        for name, hexc in self.TEST_COLOURS:
            btn = QPushButton(name)
            btn.clicked.connect(lambda _, h=hexc: self.set_test(h))
            test_row.addWidget(btn)
        layout.addLayout(test_row)

        self.sliders = []
        # Coalesce slider drags into one device write per 60 ms
        self._apply_timer = QTimer(self)
        self._apply_timer.setSingleShot(True)
        self._apply_timer.setInterval(60)
        self._apply_timer.timeout.connect(self.apply)
        for i, channel in enumerate(("Red", "Green", "Blue")):
            row = QHBoxLayout()
            row.addWidget(QLabel(channel))
            sl = QSlider(Qt.Horizontal)
            sl.setRange(0, 100)
            sl.setValue(gains[i])
            value = QLabel(f"{gains[i]}%")
            value.setFixedWidth(40)
            sl.valueChanged.connect(lambda v, lab=value: (lab.setText(f"{v}%"), self._apply_timer.start()))
            row.addWidget(sl)
            row.addWidget(value)
            layout.addLayout(row)
            self.sliders.append(sl)

        buttons = QHBoxLayout()
        reset = QPushButton("Reset key")
        reset.clicked.connect(lambda: [s.setValue(100) for s in self.sliders])
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save")
        save.clicked.connect(self.accept)
        buttons.addWidget(reset)
        buttons.addStretch(1)
        buttons.addWidget(cancel)
        buttons.addWidget(save)
        layout.addLayout(buttons)
        self.set_test(self.test_hex)

    def set_test(self, hexc):
        self.test_hex = hexc
        names = bl._all_key_names("keys")
        bl._run_set_leds("keys", [f"{k}={hexc}" for k in names])
        self.apply()  # this key shows the sliders' current (unsaved) values

    def gains(self):
        return [s.value() for s in self.sliders]

    def apply(self):
        """Preview only -- nothing is saved until Save is clicked, so a
        stray right-click or slider nudge can't leave a key miscoloured
        (that happened: Arrow down saved with green at 0%, showed pink)."""
        directive = bl._fix_directive(f"{self.key_name}={self.test_hex}", {self.key_name: self.gains()})
        bl._run_set_leds("keys", [directive], raw=True)

    def accept(self):
        bl.save_key_fix(self.key_name, self.gains())
        super().accept()

    def done(self, result):
        self._apply_timer.stop()  # a pending preview must not land after the restore
        if self._saved:
            bl._run_set_leds("keys", [f"{k}={v.lstrip('#')}" for k, v in self._saved.items()])
        super().done(result)


class GKeysTab(QWidget):
    """M1/M2/M3 profile toggle + G1-G9 macro buttons, as a single
    compact horizontal strip -- lives directly under the canvas (see
    MainView), not in its own tab/panel, so it has to be short.
    MR is intentionally NOT a profile here -- it's a literal
    macro-record toggle for the future physical-key-driven daemon, not
    a 4th GUI profile (the user's explicit decision earlier in this
    project)."""
    IDLE_TEXT = "Macros (click a G-key)"

    def __init__(self, canvas=None):
        super().__init__()
        self.canvas = canvas
        self.current_profile = "M1"

        # Wrapped in its own QVBoxLayout with a thin rule on top -- real
        # complaint from live use: sitting directly under the canvas
        # with no visual break, this strip read as part of the keyboard
        # image rather than its own distinct macro-editing section.
        outer = QVBoxLayout()
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        layout = QHBoxLayout()
        layout.setContentsMargins(12, 4, 12, 4)
        layout.setSpacing(8)

        self.status_label = QLabel(self.IDLE_TEXT)
        self.status_label.setMinimumWidth(170)
        self.status_label.setToolTip(
            "Click a G-key to assign a macro or command.\n"
            "Or on the keyboard: press MR, press a G-key, type, press MR again.")
        layout.addWidget(self.status_label)
        self._macros_mtime = None
        self._record_state = ""
        layout.addSpacing(12)

        self.profile_buttons = {}
        for name in ("M1", "M2", "M3"):
            btn = QPushButton(name)
            btn.setObjectName("ZoneButton")
            btn.setCheckable(True)
            btn.setFixedWidth(42)
            btn.clicked.connect(lambda _, n=name: self.select_profile(n))
            layout.addWidget(btn)
            self.profile_buttons[name] = btn

        layout.addSpacing(12)
        layout.addWidget(_vseparator())
        layout.addSpacing(12)

        self.key_buttons = {}
        for i in range(1, 10):
            name = f"G{i}"
            btn = QPushButton(name)
            btn.setObjectName("ZoneButton")
            btn.setFixedWidth(46)
            btn.clicked.connect(lambda _, n=name: self.open_key_dialog(n))
            layout.addWidget(btn)
            self.key_buttons[name] = btn

        outer.addLayout(layout)
        self.setLayout(outer)
        # Start on the profile the keyboard is already on (the daemon
        # writes it down), not always M1: opening the app used to switch
        # the G-keys back to the M1 macros.
        try:
            live = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"), "g910_macro_profile").read_text().strip()
        except OSError:
            live = ""
        self.select_profile(live if live in ("M1", "M2", "M3") else "M1")  # also lights the LED + syncs the canvas

        # Physical M1/M2/M3 presses go through g910_macro_daemon.py
        # (not this app -- confirmed there's no listener here at all,
        # that daemon is what closes the gap), which writes the active
        # profile to a status file. Poll it so the GUI follows physical
        # presses too, not just its own buttons -- same pattern as the
        # G510s app's poll_active_profile.
        self.profile_poll_timer = QTimer(self)
        self.profile_poll_timer.timeout.connect(self.poll_active_profile)
        self.profile_poll_timer.start(500)

    def select_profile(self, name):
        self.current_profile = name
        for n, btn in self.profile_buttons.items():
            btn.setChecked(n == name)
        ok, err = bl.set_mkey_led(name)
        if not ok:
            print(f"FAILED to light {name} LED: {err}")
        if self.canvas is not None:
            self.canvas.set_active_mkey(name)
        self._write_active_profile(name)
        self.refresh_assigned_keys()

    def _write_active_profile(self, name):
        """Real bug found and fixed: clicking M1/M2/M3 here used to
        only update the LED/canvas -- never told g910_macro_daemon.py,
        so a real G-key press right after would replay the OLD
        profile's macro while the screen showed the new one, and
        poll_active_profile() below would silently revert the GUI back
        within ~500ms since this file never changed. Same class of bug
        found and fixed on the sibling G510s app/daemon. The daemon now
        reads this file back on every wake (see its read_active_profile
        docstring), not just when it writes it itself on a physical
        M-key press."""
        runtime = os.environ.get("XDG_RUNTIME_DIR", "/tmp")
        Path(runtime, "g910_macro_profile").write_text(name)

    def refresh_assigned_keys(self):
        """Gold border on G-keys with a macro saved in the CURRENT
        profile, so it's visible at a glance which keys are already
        programmed without opening every dialog -- requested by the
        user, matching what the sibling G510s app's canvas just got."""
        assigned = load_macros().get(self.current_profile, {})
        for name, btn in self.key_buttons.items():
            btn.setStyleSheet("border: 2px solid #d4af37;" if name in assigned else "")

    def poll_active_profile(self):
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
        try:
            live = (runtime / "g910_macro_profile").read_text().strip()
        except Exception:
            live = None
        if live in self.profile_buttons and live != self.current_profile:
            self.select_profile(live)

        # MR quick-record status from the daemon ('' / 'armed' / 'recording G3')
        try:
            state = (runtime / "g910_macro_record").read_text().strip()
        except Exception:
            state = ""
        if state != self._record_state:
            self._record_state = state
            if state == "armed":
                text, colour = "MR armed: press a G-key", "#d4af37"
            elif state.startswith("recording"):
                text, colour = f"Recording {state.split()[-1]}: MR to save", "#ff5c5c"
            else:
                text, colour = self.IDLE_TEXT, ""
            self.status_label.setText(text)
            self.status_label.setStyleSheet(f"color: {colour};" if colour else "")

        # A macro recorded with MR lands in the file behind the app's back
        try:
            mtime = MACROS_FILE.stat().st_mtime
        except OSError:
            mtime = None
        if mtime != self._macros_mtime:
            self._macros_mtime = mtime
            self.refresh_assigned_keys()

    def open_key_dialog(self, gkey):
        dlg = MacroRecordDialog(self.current_profile, gkey, self)
        dlg.exec_()
        self.refresh_assigned_keys()  # macro may have just been saved/cleared


# --- Profiles tab: save/load full lighting snapshots -------------------

class ProfilesTab(QWidget):
    """Save the CURRENT live color of every key (across keys/gkeys/logo
    -- media excluded, see g910_backlight.PROFILE_BLOCKS) as a named
    profile; load a saved one back to instantly reapply that whole
    combination. Backend already verified directly against the real
    device before this UI was wired to it -- save/load/delete/list all
    confirmed working (real snapshot captured, real color match
    confirmed after replay). Takes MainView's canvas so a
    successful Load can refresh the preview to match -- otherwise the
    canvas would keep showing whatever was there before the load."""
    def __init__(self, canvas, sidebar, status_label):
        super().__init__()
        self.canvas = canvas
        # Needed to stop a running effect before a save/load: reading
        # the static colours off the keyboard only works while nothing
        # is animating them.
        self.sidebar = sidebar
        self.status_label = status_label
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        card, layout = _card("Profiles")
        outer.addWidget(card)
        self.setMinimumWidth(230)

        save_btn = QPushButton("Save Current Lighting...")
        save_btn.setObjectName("Primary")
        save_btn.setToolTip("Saves every key's colour, and the running effect, under a name")
        save_btn.clicked.connect(self.on_save)
        layout.addWidget(save_btn)

        self.list_layout = QVBoxLayout()
        self.list_layout.setSpacing(4)
        self.list_layout.setContentsMargins(0, 0, 4, 0)
        self.list_container = QWidget()
        self.list_container.setLayout(self.list_layout)
        self.profiles_scroll = QScrollArea()
        self.profiles_scroll.setWidgetResizable(True)
        self.profiles_scroll.setFrameShape(QFrame.NoFrame)
        self.profiles_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # Sized by the row of cards it sits in, never by its own
        # content: any number of profiles scrolls inside it.
        self.profiles_scroll.setMinimumHeight(110)
        self.profiles_scroll.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Ignored)
        self.profiles_scroll.setWidget(self.list_container)
        layout.addWidget(self.profiles_scroll, 1)

        self.refresh_list()

    def refresh_list(self):
        while self.list_layout.count():
            item = self.list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()

        names = bl.list_profiles()
        if not names:
            empty = QLabel("No profiles yet. Set the keyboard up the way you like, then save it here.")
            empty.setObjectName("Hint")
            empty.setWordWrap(True)
            self.list_layout.addWidget(empty)
            self.list_layout.addStretch()
            return
        effects = {n: (e.get("effect") if isinstance(e, dict) else None) for n, e in bl.load_profiles().items()}
        for name in names:
            row = QWidget()
            row.setObjectName("ProfileRow")
            row.setAttribute(Qt.WA_StyledBackground, True)
            row.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            entry = QHBoxLayout(row)
            entry.setContentsMargins(10, 4, 4, 4)
            entry.setSpacing(4)
            name_label = QLabel(name)
            name_label.setMinimumWidth(40)
            name_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            effect = effects.get(name)
            kind = effect.get("kind") if isinstance(effect, dict) else None
            name_label.setToolTip(name + (f"\nIncludes the {fx.EFFECTS[kind][0]} effect" if kind in fx.EFFECTS else ""))
            entry.addWidget(name_label, 1)
            if kind in fx.EFFECTS:
                tag = QLabel("FX")
                tag.setObjectName("ChipAccent")
                tag.setToolTip(f"Includes the {fx.EFFECTS[kind][0]} effect")
                entry.addWidget(tag)
            load_btn = QPushButton("Load")
            load_btn.clicked.connect(lambda _, n=name: self.on_load(n))
            entry.addWidget(load_btn)
            delete_btn = QPushButton("\u2715")
            delete_btn.setObjectName("Quiet")
            delete_btn.setToolTip(f'Delete "{name}"')
            delete_btn.clicked.connect(lambda _, n=name: self.on_delete(n))
            entry.addWidget(delete_btn)
            self.list_layout.addWidget(row)

        self.list_layout.addStretch()

    def on_save(self):
        name, ok = QInputDialog.getText(self, "Save Profile", "Profile name:")
        name = name.strip()
        if not ok or not name:
            return
        if name in bl.list_profiles():
            confirm = QMessageBox.question(
                self, "Overwrite?", f'A profile named "{name}" already exists. Overwrite it?',
            )
            if confirm != QMessageBox.Yes:
                return
        # Capture what's running BEFORE stopping it -- stopping first
        # would lose exactly the information being saved. speed_pct
        # and (for breathing) the real base colour come straight off
        # the live thread's own attributes, not re-derived from
        # whatever the hex field/slider happen to show right now.
        effect = None
        running = self.sidebar.effect_cfg
        if running is not None:
            effect = {k: running[k] for k in ("kind", "target", "speed_pct", "colour")}
        self.sidebar._stop_effect()
        success, err = bl.save_profile(name, effect=effect)
        if effect:  # saving had to pause it to read the static colours; carry on
            self.sidebar._start_effect(effect["kind"], effect["target"])
        if success:
            self.status_label.setText(f'Saved current lighting as "{name}".')
            self.refresh_list()
        else:
            self.status_label.setText(f"FAILED: {err}")

    def on_load(self, name):
        self.sidebar._stop_effect()  # same device-contention reason as on_save
        success, err, effect = bl.load_profile(name)
        if not success:
            self.status_label.setText(f"FAILED: {err}")
            return
        self.canvas.sync_from_device()
        if effect and effect.get("kind") in fx.EFFECTS:
            sb = self.sidebar
            target = effect.get("target", WHOLE_KEYBOARD)
            if "base_rgb" in effect:  # profiles saved before v1.20
                effect["colour"] = "%02x%02x%02x" % tuple(effect["base_rgb"])
            if effect.get("colour"):
                sb.hex_edit.setText(effect["colour"])
            sb.speed_slider.setValue(effect.get("speed_pct", 100))
            sb.zone_only_box.setChecked(target in ZONE_KEYS)
            if target in ZONE_KEYS:
                sb.select_target(target)
            sb._start_effect(effect["kind"], target if target in ZONE_KEYS else WHOLE_KEYBOARD)
            self.status_label.setText(f'Loaded "{name}" -- resuming {fx.EFFECTS[effect["kind"]][0]}.')
        else:
            self.status_label.setText(f'Loaded "{name}".')

    def on_delete(self, name):
        confirm = QMessageBox.question(self, "Delete profile?", f'Delete "{name}"?')
        if confirm != QMessageBox.Yes:
            return
        success, err = bl.delete_profile(name)
        if success:
            self.status_label.setText(f'Deleted "{name}".')
            self.refresh_list()
        else:
            self.status_label.setText(f"FAILED: {err}")


class LockPanel(QWidget):
    """Turns the keyboard and/or the mouse off so they can be wiped
    without unplugging them.

    Keyboard: grabs every input device the G910 exposes (typing keys
    and media keys) and holds an flock the macro daemon checks, so
    G1-G9/M1-M3/MR do nothing either. Unlock with a mouse click.

    Mouse: grabs every real mouse (and the extra keyboard interface
    gaming mice expose for their side buttons). Unlock with the
    Ctrl+Alt+M hotkey, which is read straight from the keyboards and
    so still works while the keyboard is locked too -- it unlocks
    both. "1 min" is the same lock with a timer that ends it by itself.

    Everything belongs to this process: closing or crashing the app
    always unlocks both devices."""
    G910_USB_ID = (0x046D, 0xC335)
    BUS_VIRTUAL = 0x06
    TIMED_SECONDS = 60
    POLL_MS = 50
    HOTKEY_TEXT = "Ctrl+Alt+M"
    CTRL = {ecodes.KEY_LEFTCTRL, ecodes.KEY_RIGHTCTRL}
    ALT = {ecodes.KEY_LEFTALT, ecodes.KEY_RIGHTALT}

    def __init__(self, status_label):
        super().__init__()
        self.status_label = status_label
        self.kbd_devs = []       # grabbed G910 devices
        self.mouse_devs = []     # grabbed mouse devices
        self.listen_devs = []    # other keyboards, open (not grabbed) for the hotkey
        self.lock_file = None
        self.mouse_deadline = None
        self.pressed = set()
        self.hotkey_hit = False

        layout = QVBoxLayout()
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.kbd_btn = QPushButton()
        self.kbd_btn.setToolTip("Turns the keyboard's keys off so you can clean it.\n"
                                "Click again with the mouse to turn them back on.")
        self.kbd_btn.clicked.connect(self.toggle_keyboard)
        self.mouse_btn = QPushButton()
        self.mouse_btn.setToolTip(f"Turns the mouse off so you can clean it.\n"
                                  f"Press {self.HOTKEY_TEXT} on the keyboard to turn it back on.")
        self.mouse_btn.clicked.connect(lambda: self.lock_mouse(timed=False))
        self.timed_btn = QPushButton()
        self.timed_btn.setToolTip(f"Turns the mouse off for {self.TIMED_SECONDS} seconds, then back on by itself.\n"
                                  f"{self.HOTKEY_TEXT} ends it early.")
        self.timed_btn.clicked.connect(lambda: self.lock_mouse(timed=True))
        hint = QLabel(f"Wipe it down without unplugging anything. The keyboard turns white while locked "
                      f"so the dirt shows.\n\nUnlock the mouse with {self.HOTKEY_TEXT}.")
        hint.setObjectName("Hint")
        hint.setWordWrap(True)
        for w in (self.kbd_btn, self.mouse_btn, self.timed_btn, hint):
            layout.addWidget(w)
        self.setLayout(layout)

        # Runs only while something is locked: reads the hotkey, runs the
        # timer, and notices a replug (fresh devices nothing has grabbed).
        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll)
        self._refresh()

    # -- device discovery -------------------------------------------
    @staticmethod
    def _is_keyboard(dev):
        keys = dev.capabilities().get(ecodes.EV_KEY, [])
        return ecodes.KEY_M in keys and ecodes.KEY_LEFTCTRL in keys

    def _is_real(self, dev):
        # uinput devices (ydotool, remote-desktop tools) have no phys
        return dev.info.bustype != self.BUS_VIRTUAL and bool(dev.phys)

    def _open_all(self):
        devs = []
        for path in evdev.list_devices():
            try:
                devs.append(evdev.InputDevice(path))
            except OSError:
                continue
        return devs

    @staticmethod
    def _close(devs, ungrab=False):
        for dev in devs:
            if ungrab:
                try:
                    dev.ungrab()
                except OSError:
                    pass
            try:
                dev.close()
            except OSError:
                pass

    # -- keyboard ---------------------------------------------------
    def toggle_keyboard(self):
        if self.kbd_devs:
            self.unlock_keyboard()
            self.status_label.setText("Keyboard unlocked.")
        elif self.lock_keyboard():
            self.status_label.setText("Keyboard locked. Its keys do nothing until you click the button again.")
        else:
            self.status_label.setText("Could not lock the keyboard (not plugged in, or its input devices are not readable).")

    def lock_keyboard(self):
        devices = []
        try:
            for dev in self._open_all():
                if (dev.info.vendor, dev.info.product) != self.G910_USB_ID:
                    dev.close()
                    continue
                devices.append(dev)
                dev.grab()
            if not devices:
                return False
            self.lock_file = open(cleaning_lock_path(), "w")
            fcntl.flock(self.lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            # Half a lock would be a lie: all of it, or none.
            self.kbd_devs = devices
            self.unlock_keyboard()
            return False
        self.kbd_devs = devices
        self._refresh()
        return True

    def unlock_keyboard(self):
        self._close(self.kbd_devs, ungrab=True)
        self.kbd_devs = []
        if self.lock_file is not None:
            self.lock_file.close()  # drops the flock
            self.lock_file = None
        self._refresh()

    # -- mouse ------------------------------------------------------
    def lock_mouse(self, timed):
        if self.mouse_devs:
            return
        devs = self._open_all()
        held = {d.path for d in self.kbd_devs}
        mouse_ids = {(d.info.vendor, d.info.product) for d in devs
                     if self._is_real(d)
                     and ecodes.REL_X in d.capabilities().get(ecodes.EV_REL, [])
                     and ecodes.BTN_LEFT in d.capabilities().get(ecodes.EV_KEY, [])}
        mice, listen, rest = [], [], []
        for d in devs:
            if d.path in held:
                rest.append(d)
            elif self._is_real(d) and (d.info.vendor, d.info.product) in mouse_ids:
                mice.append(d)
            elif self._is_keyboard(d):
                listen.append(d)
            else:
                rest.append(d)
        self._close(rest)
        # Without a real keyboard to type the hotkey on, an untimed lock
        # would be a lock-out: only the timed one is allowed then.
        real_keyboards = [d for d in listen + self.kbd_devs if self._is_real(d) and self._is_keyboard(d)]
        if not mice or (not timed and not real_keyboards):
            self._close(mice + listen)
            self.status_label.setText("No mouse found to lock. If one is plugged in, your user needs the 'input' group (see INSTALL.md)."
                                      if not mice else
                                      f"No keyboard found for {self.HOTKEY_TEXT}. Use the 1 minute lock instead.")
            return
        try:
            for d in mice:
                d.grab()
        except OSError:
            self._close(mice, ungrab=True)
            self._close(listen)
            self.status_label.setText("Could not lock the mouse (its input devices are not readable).")
            return
        self.mouse_devs, self.listen_devs = mice, listen
        self.mouse_deadline = time.monotonic() + self.TIMED_SECONDS if timed else None
        self.pressed.clear()
        self.hotkey_hit = False
        self.status_label.setText(f"Mouse locked. Press {self.HOTKEY_TEXT} to unlock it.")
        self._refresh()

    def unlock_mouse(self, why="Mouse unlocked."):
        self._close(self.mouse_devs, ungrab=True)
        self._close(self.listen_devs)
        self.mouse_devs, self.listen_devs, self.mouse_deadline = [], [], None
        self.pressed.clear()
        self.status_label.setText(why)
        self._refresh()

    def unlock_all(self):
        if self.mouse_devs:
            self.unlock_mouse()
        if self.kbd_devs:
            self.unlock_keyboard()

    # -- while locked -----------------------------------------------
    def _drain(self, devs, watch_keys):
        """Reads away everything pending. Returns the devices that died."""
        dead = []
        for dev in devs:
            try:
                while True:
                    event = dev.read_one()
                    if event is None:
                        break
                    if watch_keys and event.type == ecodes.EV_KEY:
                        if event.value:
                            self.pressed.add(event.code)
                        else:
                            self.pressed.discard(event.code)
                        # Checked per event, not once per poll: a fast
                        # press+release can land inside a single read.
                        if (self.pressed & self.CTRL and self.pressed & self.ALT
                                and ecodes.KEY_M in self.pressed):
                            self.hotkey_hit = True
            except OSError:
                dead.append(dev)
        return dead

    def _poll(self):
        watching = bool(self.mouse_devs)
        if self._drain(self.kbd_devs, watching):
            self.unlock_keyboard()
            self.status_label.setText("Keyboard was reconnected, so it is unlocked again.")
        for dev in self._drain(self.listen_devs, watching):
            self.listen_devs.remove(dev)
            self._close([dev])
        if not self.mouse_devs:
            return
        if self._drain(self.mouse_devs, False):
            self.unlock_mouse("Mouse was reconnected, so it is unlocked again.")
        elif self.hotkey_hit:
            self.unlock_all()
            self.status_label.setText("Unlocked with the hotkey.")
        elif self.mouse_deadline is not None and time.monotonic() >= self.mouse_deadline:
            self.unlock_mouse("Mouse unlocked: the minute is up.")
        elif self.mouse_deadline is None and not any(
                self._is_real(d) for d in self.listen_devs + self.kbd_devs):
            self.unlock_mouse("Keyboard was unplugged, so the mouse is unlocked again.")
        elif self.mouse_deadline is not None:
            self._refresh()  # countdown

    def _refresh(self):
        if self.kbd_devs or self.mouse_devs:
            if not self.poll_timer.isActive():
                self.poll_timer.start(self.POLL_MS)
        else:
            self.poll_timer.stop()
        mouse_locked = bool(self.mouse_devs)
        timed = mouse_locked and self.mouse_deadline is not None
        left = max(0, round(self.mouse_deadline - time.monotonic())) if timed else 0
        looks = (
            (self.kbd_btn, bool(self.kbd_devs), "Keyboard LOCKED", "Lock Keyboard"),
            (self.mouse_btn, mouse_locked and not timed, "Mouse LOCKED", "Lock Mouse"),
            (self.timed_btn, timed, f"Mouse LOCKED 0:{left:02d}", "Lock Mouse for 1 Minute"),
        )
        for btn, locked, locked_text, text in looks:
            text, name = (locked_text, "LockOn") if locked else (text, "")
            if btn.text() != text:
                btn.setText(text)
            if btn.objectName() != name:
                btn.setObjectName(name)
                btn.style().unpolish(btn)
                btn.style().polish(btn)
        self.mouse_btn.setEnabled(not mouse_locked or not timed)
        self.timed_btn.setEnabled(not mouse_locked or timed)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("G910 Control")
        self.setStyleSheet(STYLESHEET)

        # No tabs anymore -- Backlight/G-Keys/Profiles are all one
        # single view now (G-Keys and Profiles used to be separate
        # tabs, moved in one at a time into what used to be empty
        # space around the canvas, by request).
        self.setCentralWidget(MainView())

        # Size to the actual content instead of a hardcoded guess --
        # was 1500x460, but the real layout needs less width than that
        # (left a real, visible empty gap on the right of the window).
        # adjustSize() sizes to the layout's real sizeHint, so this
        # keeps tracking reality as panels change instead of rotting
        # into another stale hardcoded number.
        self.adjustSize()

    def closeEvent(self, event):
        # A running effect is the daemon's and carries on; only this
        # window's preview of it ends.
        for sidebar in self.findChildren(ColorModeSidebar):
            sidebar.effect_timer.stop()
        for panel in self.findChildren(LockPanel):
            panel.unlock_all()  # never leave anything locked behind a closed window
        super().closeEvent(event)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setApplicationName("g910-control")
    app.setDesktopFileName("g910-control")  # lets Wayland/KDE match the window to its launcher + icon
    icon = QIcon.fromTheme("g910-control")
    if icon.isNull():  # running from a checkout, not installed
        icon = QIcon(str(Path(__file__).resolve().parent.parent / "packaging" / "g910-control" / "g910-control.svg"))
    app.setWindowIcon(icon)
    win = MainWindow()
    win.show()
    sys.exit(app.exec_())
