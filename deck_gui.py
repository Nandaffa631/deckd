#!/usr/bin/env python3
"""deck_gui - manage deckd apps, icons, and the user service."""

import configparser
import glob
import json
import math
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time

try:  # Pillow ships in the deckd venv; the UI still runs without it.
    from PIL import Image, ImageFilter
except Exception:  # pragma: no cover - optional visual enhancement
    Image = None
    ImageFilter = None

import yaml
from PyQt5.QtCore import (
    QAbstractAnimation, QEasingCurve, QElapsedTimer, QEvent, QObject, QPoint,
    QPointF, QPropertyAnimation, QRect, QRectF, QSize, Qt, QTimer,
    QVariantAnimation, pyqtSignal,
)
from PyQt5.QtGui import (
    QColor, QConicalGradient, QFont, QFontDatabase, QFontMetrics, QIcon, QImage,
    QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap,
    QRadialGradient,
)
from PyQt5.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
    QFileDialog, QFrame, QGraphicsDropShadowEffect, QGraphicsOpacityEffect,
    QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMainWindow, QMessageBox, QPushButton, QScrollArea, QShortcut, QSizePolicy,
    QStackedWidget, QStatusBar, QStyle, QStyledItemDelegate, QVBoxLayout,
    QWidget,
)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)
import deck_assets
import deck_oled
import obs_client

IS_WINDOWS = os.name == "nt"
DEFAULT_PORT = "auto" if IS_WINDOWS else "/dev/ttyUSB0"
CONFIG_PATH = os.path.join(BASE_DIR, "config.yaml")
ICONS_DIR = os.path.join(BASE_DIR, "icons")
ICON_SIZE = 64
PLACEHOLDER_PREFIX = "placeholder-"
DESKTOP_DIRS = ["/usr/share/applications", os.path.expanduser("~/.local/share/applications")]
SERVICE = "deckd.service"
PID_PATH = os.path.join(BASE_DIR, "deckd.pid")
CACHE_DIR = os.path.join(BASE_DIR, "cache")
MEDIA_EXTENSIONS = (".gif", ".png", ".jpg", ".jpeg", ".webp")
LOG_PATH = os.path.join(BASE_DIR, "deckd.log")
UNIT_PATH = os.path.join(
    os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
    "systemd", "user", SERVICE,
)

THEME_ALIASES = {
    "firefox": ("firefox",),
    "nemo": ("system-file-manager", "nemo", "folder"),
    "nautilus": ("system-file-manager", "nautilus", "folder"),
    "thunar": ("system-file-manager", "thunar", "folder"),
    "caja": ("system-file-manager", "caja", "folder"),
    "pcmanfm": ("system-file-manager", "pcmanfm", "folder"),
    "dolphin": ("system-file-manager", "dolphin", "folder"),
    "x-terminal-emulator": ("utilities-terminal", "terminal"),
    "gnome-terminal": ("utilities-terminal", "terminal"),
    "konsole": ("utilities-terminal", "terminal"),
    "xfce4-terminal": ("utilities-terminal", "terminal"),
    "alacritty": ("utilities-terminal", "terminal"),
    "kitty": ("utilities-terminal", "terminal"),
    "gnome-screenshot": ("applets-screenshooter", "camera-photo"),
    "cinnamon-screensaver-command": ("system-lock-screen", "lock"),
    "wmctrl": ("video-display", "desktop"),
    "pactl": ("audio-volume-muted",),
}

NAME_ALIASES = {
    "firefox": ("firefox",),
    "files": ("system-file-manager", "folder"),
    "terminal": ("utilities-terminal", "terminal"),
    "lock": ("system-lock-screen", "lock"),
    "shot": ("camera-photo", "applets-screenshooter"),
    "term": ("utilities-terminal", "terminal"),
    "desk": ("video-display", "desktop", "computer"),
    "mute": ("audio-volume-muted",),
    "shots": ("folder-pictures",),
}

APP_STYLE = """
QMainWindow, QDialog {
    background: #0f1319;
}
QWidget {
    color: #dbe4ee;
    font-size: 13px;
}
QWidget#Root {
    background: #0f1319;
}
QFrame#Header {
    background: #11161e;
    border: none;
    border-bottom: 1px solid #1d2833;
}
QLabel#Brand {
    color: #f4f8fb;
    font-size: 24px;
    font-weight: bold;
}
QLabel#Subtitle {
    color: #7c8fa3;
    font-size: 12px;
}
QLabel#Banner {
    background: #2a2114;
    color: #f1d9a7;
    border-bottom: 1px solid #4a3a20;
    padding: 10px 20px;
}
QLabel#Chip {
    background: #18212b;
    border: 1px solid #263240;
    border-radius: 10px;
    padding: 5px 10px;
    color: #9fb3c8;
    font-size: 12px;
}
QPushButton#ObsChip {
    background: #121821;
    border: 1px solid #263240;
    border-radius: 10px;
    padding: 6px 11px;
    color: #7c8fa3;
    font-size: 12px;
    font-weight: bold;
}
QPushButton#ObsChip:hover {
    background: #18212b;
    border-color: #3a4c60;
}
QPushButton#ObsChip[live="true"] {
    padding-left: 26px;
}
QPushButton#ObsChip[state="ready"] {
    color: #4fd1c5;
    background: #10201f;
    border-color: #2f6f68;
}
QPushButton#ObsChip[state="recording"] {
    color: #ff8f8f;
    background: #241416;
    border-color: #6b3434;
}
QPushButton#ObsChip[state="paused"] {
    color: #f6ad55;
    background: #241a0e;
    border-color: #6b4a20;
}
QPushButton#ObsChip[state="streaming"] {
    color: #9ecbff;
    background: #101d2a;
    border-color: #2f557a;
}
QPushButton#ObsChip[state="offline"] {
    color: #7c8fa3;
}
QLabel#CountBadge {
    background: #18212b;
    border: 1px solid #263240;
    border-radius: 10px;
    padding: 4px 9px;
    color: #9fb3c8;
    font-size: 12px;
    font-weight: bold;
}
QLabel#SectionLabel {
    color: #6f8296;
    font-size: 11px;
    font-weight: bold;
}
QLabel#Muted {
    color: #7c8fa3;
    font-size: 12px;
}
QLabel#AppName {
    color: #f4f8fb;
    font-size: 22px;
    font-weight: bold;
}
QLabel#AppPosition {
    color: #7c8fa3;
    font-size: 12px;
}
QLabel#MetaValue {
    color: #b8c7d6;
    font-size: 12px;
}
QLabel#CommandBox {
    background: #0b1016;
    border: 1px solid #22303e;
    border-radius: 9px;
    padding: 10px 12px;
    color: #9ed8ff;
    font-size: 12px;
}
QLabel#IconTile {
    background: #0b1016;
    border: 1px solid #263240;
    border-radius: 18px;
}
QLabel#IconTile[placeholder="true"] {
    background: #1c140b;
    border: 1px solid #7a5424;
}
QLabel#WarningBadge {
    color: #f6ad55;
    background: #241a0e;
    border: 1px solid #6b4a20;
    border-radius: 8px;
    padding: 3px 8px;
    font-size: 10px;
    font-weight: bold;
}
QFrame#Warning {
    background: #241a0e;
    border: 1px solid #6b4a20;
    border-radius: 10px;
}
QLabel#WarningText {
    color: #f6ad55;
    font-size: 12px;
}
QLabel#ObsBadge {
    color: #7de3d8;
    background: #10211f;
    border: 1px solid #2f6f68;
    border-radius: 8px;
    padding: 3px 8px;
    font-size: 10px;
    font-weight: bold;
}
QFrame#ObsCard {
    background: #101a21;
    border: 1px solid #23404a;
    border-radius: 12px;
}
QLabel#ObsActionName {
    color: #e8fbf8;
    font-size: 15px;
    font-weight: bold;
}
QLabel#ObsActionText {
    color: #8fb3ad;
    font-size: 12px;
}
QLabel#ObsLive {
    color: #4fd1c5;
    font-size: 12px;
    font-weight: bold;
}
QLabel#ObsLive[state="recording"] {
    color: #ff8f8f;
}
QLabel#ObsLive[state="paused"] {
    color: #f6ad55;
}
QLabel#ObsLive[state="streaming"] {
    color: #9ecbff;
}
QLabel#ObsLive[state="offline"] {
    color: #7c8fa3;
}
QLabel#ObsTest {
    color: #9fb3c8;
    font-size: 12px;
}
QLabel#ObsTest[state="ok"] {
    color: #59e3a4;
}
QLabel#ObsTest[state="error"] {
    color: #ff8f8f;
}
QFrame#Panel {
    background: #121821;
    border: 1px solid #1d2833;
    border-radius: 14px;
}
QLineEdit {
    background: #0b1016;
    border: 1px solid #263240;
    border-radius: 9px;
    padding: 8px 10px;
    color: #e6edf3;
    selection-background-color: #4fd1c5;
    selection-color: #071210;
    font-size: 13px;
}
QLineEdit:focus {
    border: 1px solid #4fd1c5;
}
QLineEdit:disabled {
    color: #607080;
    background: #121821;
}
QComboBox {
    background: #0b1016;
    border: 1px solid #263240;
    border-radius: 9px;
    padding: 8px 10px;
    color: #e6edf3;
    font-size: 13px;
}
QComboBox:focus {
    border: 1px solid #4fd1c5;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background: #121821;
    border: 1px solid #263240;
    color: #e6edf3;
    outline: 0;
    selection-background-color: #1a2733;
    selection-color: #f4f8fb;
    padding: 4px;
}
QPushButton {
    background: #1a2430;
    border: 1px solid #2a3745;
    border-radius: 9px;
    padding: 8px 14px;
    color: #c9d6e3;
    font-size: 13px;
    font-weight: bold;
}
QPushButton:hover {
    background: #223040;
    border-color: #3a4c60;
}
QPushButton:pressed {
    background: #141c25;
}
QPushButton:disabled {
    color: #5d7083;
    background: #151c24;
    border-color: #222d38;
}
QPushButton#Tab, QPushButton#Segment {
    background: transparent;
    border: 1px solid transparent;
    color: #7c8fa3;
}
QPushButton#Segment {
    border-color: #263240;
}
QPushButton#Tab:hover, QPushButton#Segment:hover {
    color: #e6edf3;
}
QPushButton#Tab:checked, QPushButton#Segment:checked {
    background: #223040;
    border-color: #3a4c60;
    color: #f4f8fb;
}
QPushButton#Tab:focus, QPushButton#Segment:focus {
    border-color: #4fd1c5;
}
QPushButton#Primary {
    background: #4fd1c5;
    border: 1px solid #4fd1c5;
    color: #071210;
}
QPushButton#Primary:hover {
    background: #6ee7db;
    border-color: #6ee7db;
}
QPushButton#Primary:pressed {
    background: #38b2a8;
}
QPushButton#Primary:disabled {
    background: #2a5450;
    border-color: #2f5f5a;
    color: #a7cbc6;
}
QPushButton#Danger {
    background: #20161a;
    border: 1px solid #3d262c;
    color: #ff9a9a;
}
QPushButton#Danger:hover {
    background: #2b1c21;
    border-color: #6b3a45;
}
QPushButton#IconButton {
    min-width: 34px;
    max-width: 34px;
    min-height: 34px;
    max-height: 34px;
    padding: 0px;
    font-size: 16px;
}
QListWidget {
    background: #0b1016;
    border: 1px solid #22303e;
    border-radius: 10px;
    outline: 0;
    padding: 4px;
}
QListWidget::item {
    padding: 6px;
    border-radius: 7px;
}
QListWidget::item:hover {
    background: #18212b;
}
QListWidget::item:selected {
    background: #1a2733;
    color: #f4f8fb;
}
QListWidget#AppList {
    background: transparent;
    border: none;
    padding: 0px;
}
QListWidget#AppList::item {
    background: transparent;
    padding: 0px;
}
QListWidget#AppList::item:hover {
    background: transparent;
}
QListWidget#AppList::item:selected {
    background: transparent;
}
QScrollBar:vertical {
    background: transparent;
    width: 8px;
    margin: 2px;
}
QScrollBar::handle:vertical {
    background: #2a3745;
    border-radius: 4px;
    min-height: 30px;
}
QScrollBar::handle:vertical:hover {
    background: #3a4c60;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: transparent;
}
QCheckBox {
    color: #9fb3c8;
    spacing: 8px;
    font-size: 12px;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border: 1px solid #3a4c60;
    border-radius: 4px;
    background: #0b1016;
}
QCheckBox::indicator:hover {
    border-color: #4fd1c5;
}
QCheckBox::indicator:checked {
    background: #4fd1c5;
    border: 1px solid #4fd1c5;
}
QCheckBox#ObsActionCheck {
    padding: 8px 8px;
    border-radius: 8px;
    color: #dbe4ee;
    font-size: 12px;
}
QCheckBox#ObsActionCheck:hover {
    background: #18212b;
}
QCheckBox#ObsActionCheck:disabled {
    color: #5d7083;
}
QScrollArea#ObsActionScroll {
    background: transparent;
    border: none;
}
QScrollArea#ObsActionScroll QWidget#qt_scrollarea_viewport {
    background: #0b1016;
}
QWidget#ObsActionList {
    background: #0b1016;
    border: 1px solid #22303e;
    border-radius: 10px;
}
QStatusBar {
    background: transparent;
    border: none;
    color: #7c8fa3;
    font-size: 12px;
}
QStatusBar::item {
    border: none;
}
QStatusBar QPushButton {
    padding: 4px 8px;
    border-radius: 7px;
    font-size: 12px;
}
QFrame#GlassDock {
    background: transparent;
    border: none;
    border-radius: 19px;
}
QLabel#DockMessage {
    color: #8296aa;
    font-size: 12px;
}
QFrame#DockDivider {
    background: rgba(255, 255, 255, 0.08);
    border: none;
}
QFrame#GlassToast {
    background: transparent;
    border: none;
    border-radius: 16px;
}
QFrame#GlassToast[kind="warning"] {
    background: transparent;
    border: none;
}
QLabel#ToastMessage {
    color: #edf4f8;
    font-size: 13px;
    font-weight: 600;
}
QLabel#ServiceState {
    border-radius: 9px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: bold;
}
QLabel#ServiceState[state="running"] {
    color: #59e3a4;
    background: #10251b;
}
QLabel#ServiceState[state="stopped"] {
    color: #ff8f8f;
    background: #251416;
}
QLabel#ServiceState[state="not-installed"] {
    color: #8b9bad;
    background: #18212b;
}
QLabel#DialogTitle {
    color: #f4f8fb;
    font-size: 20px;
    font-weight: bold;
}
QLabel#DialogText {
    color: #7c8fa3;
    font-size: 12px;
}
QLabel#EmptyTitle {
    color: #dbe4ee;
    font-size: 18px;
    font-weight: bold;
}
QLabel#EmptyText {
    color: #7c8fa3;
    font-size: 13px;
}
QStackedWidget {
    background: transparent;
}
QToolTip {
    background: #1a2430;
    color: #e6edf3;
    border: 1px solid #2a3745;
    padding: 6px;
}
QMessageBox {
    background: #121821;
}
QMessageBox QLabel {
    color: #e6edf3;
}
"""

# Motion tokens (ms) shared with the rest of the deck suite.
MOTION_MICRO = 140
MOTION_FAST = 200
MOTION_ENTER = 280
MOTION_EXIT = 190
MOTION_SETTLE = 240

ACCENT_COLOR = "#4fd1c5"


_REDUCED_MOTION = None


def reduced_motion():
    """Honor the desktop's animation preference, with an explicit override.

    Qt's UI_AnimateMenu hint stays False under the Fusion style even when
    the desktop animates, which silently disabled every motion in the app.
    On Linux, ask GNOME's animation setting instead and default to motion.
    """
    global _REDUCED_MOTION
    override = os.environ.get("DECK_REDUCE_MOTION", "").strip().lower()
    if override in ("1", "true", "yes", "on"):
        return True
    if override in ("0", "false", "no", "off"):
        return False
    if _REDUCED_MOTION is not None:
        return _REDUCED_MOTION
    _REDUCED_MOTION = False
    if sys.platform.startswith("linux"):
        try:
            result = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface",
                 "enable-animations"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, timeout=1.2)
            if result.returncode == 0:
                _REDUCED_MOTION = result.stdout.strip().lower() in (
                    "false", "0")
        except (OSError, subprocess.SubprocessError):
            pass
    return _REDUCED_MOTION


def enter_curve():
    return QEasingCurve(QEasingCurve.OutCubic)


def exit_curve():
    return QEasingCurve(QEasingCurve.InCubic)


def settle_curve():
    return QEasingCurve(QEasingCurve.OutQuint)


def spring_curve():
    """A restrained spring-ish curve: fast out, tiny overshoot."""
    curve = QEasingCurve(QEasingCurve.BezierSpline)
    curve.addCubicBezierSegment(
        QPointF(0.18, 1.06), QPointF(0.34, 1.0), QPointF(1.0, 1.0))
    return curve


def mix_color(first, second, amount):
    amount = max(0.0, min(1.0, float(amount)))
    return QColor(
        int(round(first.red() + (second.red() - first.red()) * amount)),
        int(round(first.green() + (second.green() - first.green()) * amount)),
        int(round(first.blue() + (second.blue() - first.blue()) * amount)),
        int(round(first.alpha() + (second.alpha() - first.alpha()) * amount)),
    )


def fade_widget_in(widget, duration=MOTION_ENTER, delay=0, on_finished=None):
    """Fade a simple widget/overlay in once, then drop the effect cleanly."""
    if widget is None or reduced_motion():
        if on_finished is not None:
            QTimer.singleShot(delay, on_finished)
        return None
    if widget.graphicsEffect() is not None:
        if on_finished is not None:
            QTimer.singleShot(delay, on_finished)
        return None
    effect = QGraphicsOpacityEffect(widget)
    effect.setOpacity(0.0)
    widget.setGraphicsEffect(effect)
    animation = QPropertyAnimation(effect, b"opacity", widget)
    animation.setDuration(duration)
    animation.setStartValue(0.0)
    animation.setEndValue(1.0)
    animation.setEasingCurve(enter_curve())

    def finish():
        try:
            if widget.graphicsEffect() is effect:
                effect.setOpacity(1.0)
                widget.setGraphicsEffect(None)
        except RuntimeError:
            pass
        if on_finished is not None:
            on_finished()

    animation.finished.connect(finish)
    if delay:
        timer = QTimer(widget)
        timer.setSingleShot(True)
        timer.timeout.connect(animation.start)
        timer.start(delay)
    else:
        animation.start()
    return animation


def slugify(name):
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug or "app"


def strip_field_codes(command):
    command = command.replace("%%", "\0")
    command = re.sub(r"%[a-zA-Z]", "", command)
    return command.replace("\0", "%").strip()


def read_desktop(path):
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        with open(path, encoding="utf-8", errors="replace") as handle:
            parser.read_string(handle.read(), source=path)
        entry = parser["Desktop Entry"]
    except (configparser.Error, KeyError, OSError):
        return None
    if entry.get("NoDisplay", "").strip().lower() == "true":
        return None
    if entry.get("Hidden", "").strip().lower() == "true":
        return None
    name = entry.get("Name", "").strip()
    command = strip_field_codes(entry.get("Exec", ""))
    if not name or not command:
        return None
    return {"name": name, "command": command, "icon": entry.get("Icon", "").strip()}


def read_windows_shortcuts():
    """Enumerate Start Menu .lnk shortcuts via WScript.Shell (Windows only)."""
    if not IS_WINDOWS:
        return []
    script = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$paths = @(
  [Environment]::GetFolderPath('CommonStartMenu'),
  [Environment]::GetFolderPath('StartMenu')
) | Where-Object { $_ -and (Test-Path $_) }
$ws = New-Object -ComObject WScript.Shell
$items = @()
foreach ($p in $paths) {
  $prog = Join-Path $p 'Programs'
  if (-not (Test-Path $prog)) { continue }
  Get-ChildItem -LiteralPath $prog -Recurse -Filter *.lnk -ErrorAction SilentlyContinue | ForEach-Object {
    try {
      $s = $ws.CreateShortcut($_.FullName)
      $t = [string]$s.TargetPath
      if ($t -and $t -match '\.(exe|cmd|bat|com)$') {
        $items += [PSCustomObject]@{
          name = $_.BaseName
          target = $t
          args = [string]$s.Arguments
          lnk = $_.FullName
        }
      }
    } catch {}
  }
}
$items | ConvertTo-Json -Compress -Depth 3
"""
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive",
             "-ExecutionPolicy", "Bypass", "-Command", script],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=25, creationflags=flags,
        )
        raw = result.stdout.decode("utf-8-sig", "replace").strip()
        if not raw:
            return []
        data = json.loads(raw)
        if isinstance(data, dict):
            data = [data]
    except (OSError, subprocess.SubprocessError, ValueError):
        return []
    entries = []
    skip_words = ("uninstall", "readme", "help", "website", "documentation",
                  "release notes", "license")
    for item in data or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        target = str(item.get("target") or "").strip()
        args = str(item.get("args") or "").strip()
        if not name or not target:
            continue
        low = (name + " " + target).lower()
        if any(word in low for word in skip_words):
            continue
        command = f'"{target}"'
        if args:
            command = f"{command} {args}"
        entries.append({
            "name": name,
            "command": command,
            "icon": str(item.get("lnk") or target),
            "icon_path": str(item.get("lnk") or target),
            "target": target,
        })
    return entries


def installed_apps():
    if IS_WINDOWS:
        return sorted(read_windows_shortcuts(),
                      key=lambda item: item["name"].lower())
    entries = []
    for directory in DESKTOP_DIRS:
        for path in sorted(glob.glob(os.path.join(directory, "*.desktop"))):
            entry = read_desktop(path)
            if entry:
                entries.append(entry)
    return sorted(entries, key=lambda item: item["name"].lower())


def init_icon_theme():
    """Make QIcon.fromTheme use the desktop's actual icon theme."""
    if IS_WINDOWS:
        return
    paths = [path for path in QIcon.themeSearchPaths() if path]
    for path in (os.path.expanduser("~/.local/share/icons"),
                 os.path.expanduser("~/.icons"),
                 "/usr/share/icons"):
        if os.path.isdir(path) and path not in paths:
            paths.append(path)
    QIcon.setThemeSearchPaths(paths)
    if not QIcon.fallbackThemeName():
        QIcon.setFallbackThemeName("hicolor")

    theme = QIcon.themeName() or QIcon.fallbackThemeName()
    if not theme or theme == "hicolor":
        try:
            result = subprocess.run(
                ["gsettings", "get", "org.gnome.desktop.interface", "icon-theme"],
                capture_output=True, text=True, timeout=2,
            )
            theme = result.stdout.strip().strip("'\"")
        except (OSError, subprocess.SubprocessError):
            pass
    if theme:
        QIcon.setThemeName(theme)


def command_program(command):
    """Return the first command token, preserving Windows paths and spaces."""
    command = str(command or "").strip()
    if not command:
        return ""
    if IS_WINDOWS:
        if command.startswith('"'):
            end = command.find('"', 1)
            return command[1:end] if end > 0 else command[1:]
        parts = command.split(None, 1)
        return parts[0] if parts else ""
    try:
        words = shlex.split(command)
    except ValueError:
        words = command.split()
    for word in words:
        if word in ("env", "sudo", "nohup"):
            continue
        if "=" in word and not word.startswith("/"):
            continue
        return word
    return ""


def command_executable(command):
    program = command_program(command)
    return os.path.basename(program) if program else ""


def file_icon(path):
    """Extract the Explorer icon for a Windows .exe/.lnk or image file."""
    if not path:
        return QIcon()
    try:
        if not os.path.exists(path):
            return QIcon()
        from PyQt5.QtCore import QFileInfo
        from PyQt5.QtWidgets import QFileIconProvider
        icon = QFileIconProvider().icon(QFileInfo(path))
        if not icon.isNull():
            return icon
    except Exception:
        pass
    icon = QIcon(path)
    return icon if not icon.isNull() else QIcon()


def theme_candidates(app):
    names = []

    def add(*items):
        for item in items:
            item = str(item or "").strip()
            if item and item not in names:
                names.append(item)

    add(app.get("theme_icon"))
    action = str(app.get("action") or "")
    if action:
        add(*obs_client.action_icons(action))
    command = str(app.get("command") or "")
    low = command.lower()
    if "/api/action/lock" in low:
        add("system-lock-screen", "lock")
    if "/api/action/shot" in low:
        add("camera-photo", "applets-screenshooter")
    if "/api/action/term" in low:
        add("utilities-terminal", "terminal")
    if "/api/action/desk" in low:
        add("video-display", "desktop", "computer")
    if "/api/action/mute" in low:
        add("audio-volume-muted")
    if "/api/action/files" in low:
        add("system-file-manager", "folder")
    if "xdg-open" in low and "pictures" in low:
        add("folder-pictures")

    exe = command_executable(command)
    add(*THEME_ALIASES.get(exe, (exe,)))
    add(*NAME_ALIASES.get(slugify(app.get("name", "")), ()))
    return names


def windows_action_icon(app):
    action = str(app.get("action") or "")
    names = {
        "obs.record.toggle": "record",
        "obs.record.start": "record",
        "obs.record.stop": "record",
        "obs.record.pause-toggle": "pause",
        "obs.record.pause": "pause",
        "obs.record.resume": "record",
        "obs.stream.toggle": "stream",
        "obs.stream.start": "stream",
        "obs.stream.stop": "stream",
        "obs.vcam.toggle": "webcam",
        "obs.vcam.start": "webcam",
        "obs.vcam.stop": "webcam",
        "obs.replay.save": "replay",
        "obs.replay.start": "replay",
        "obs.replay.stop": "replay",
        "obs.scene.next": "next-scene",
        "obs.scene.previous": "previous-scene",
    }
    name = names.get(action, "")
    if not name:
        return ""
    candidate = os.path.join(ICONS_DIR, name + ".png")
    return candidate if os.path.isfile(candidate) else ""


def find_theme_icon(app):
    if IS_WINDOWS:
        program = command_program(app.get("command") or "")
        if program:
            candidate = program if os.path.exists(program) \
                else (shutil.which(program) or "")
            if candidate:
                icon = file_icon(candidate)
                if not icon.isNull():
                    return candidate, icon
        if str(app.get("action") or ""):
            candidate = windows_action_icon(app)
            if candidate:
                icon = QIcon(candidate)
                if not icon.isNull():
                    return candidate, icon
        for name in theme_candidates(app):
            if os.path.isabs(name) or os.path.exists(name):
                icon = file_icon(name)
                if not icon.isNull():
                    return name, icon
        return "", QIcon()
    for name in theme_candidates(app):
        if os.path.isabs(name):
            if os.path.exists(name):
                icon = QIcon(name)
                if not icon.isNull():
                    return name, icon
            continue
        icon = QIcon.fromTheme(name)
        if not icon.isNull():
            return name, icon
    return "", QIcon()


def resolve_icon(name):
    if not name:
        return QIcon()
    if os.path.isabs(name) or (IS_WINDOWS and os.path.exists(name)):
        return file_icon(name) if IS_WINDOWS else QIcon(name)
    icon = QIcon.fromTheme(name)
    if icon.isNull():
        icon = QIcon.fromTheme(os.path.splitext(name)[0])
    return icon


def icon_image(icon):
    source = icon.pixmap(256, 256)
    if source.isNull():
        return None
    canvas = QImage(ICON_SIZE, ICON_SIZE, QImage.Format_ARGB32)
    canvas.fill(Qt.transparent)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.SmoothPixmapTransform)
    scaled = source.scaled(ICON_SIZE, ICON_SIZE, Qt.KeepAspectRatio,
                           Qt.SmoothTransformation)
    painter.drawPixmap((ICON_SIZE - scaled.width()) // 2,
                       (ICON_SIZE - scaled.height()) // 2, scaled)
    painter.end()
    return canvas


def save_image(image, rel_path):
    if image is None:
        return ""
    path = os.path.join(BASE_DIR, rel_path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if not image.save(path, "PNG"):
        return ""
    return rel_path


def save_icon(icon, name, placeholder=False):
    """Render any QIcon to a 64x64 transparent PNG and return its relative path."""
    if icon is None or icon.isNull():
        return ""
    prefix = PLACEHOLDER_PREFIX if placeholder else ""
    rel_path = f"icons/{prefix}{slugify(name)}.png"
    return save_image(icon_image(icon), rel_path)


def placeholder_image(name):
    image = QImage(ICON_SIZE, ICON_SIZE, QImage.Format_ARGB32)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(QColor("#303a45"), 2))
    painter.setBrush(QColor("#1c2127"))
    painter.drawRoundedRect(2, 2, 60, 60, 13, 13)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#ffb347"))
    painter.drawEllipse(47, 47, 10, 10)
    painter.setPen(QColor("#ffb347"))
    font = QFont()
    font.setPixelSize(30)
    font.setBold(True)
    painter.setFont(font)
    painter.drawText(image.rect(), Qt.AlignCenter,
                     (name.strip()[:1] or "?").upper())
    painter.end()
    return image


def is_placeholder(app):
    icon = str(app.get("icon") or "")
    return os.path.basename(icon).startswith(PLACEHOLDER_PREFIX)


def refresh_icon(app):
    """Resolve one app's icon from the theme, or write a marked placeholder."""
    theme_name, icon = find_theme_icon(app)
    if not icon.isNull():
        rel_path = save_icon(icon, app["name"])
        if rel_path:
            app["theme_icon"] = theme_name
    else:
        existing = str(app.get("icon") or "")
        existing_path = os.path.join(BASE_DIR, existing) if existing else ""
        if (IS_WINDOWS and existing and not is_placeholder(app)
                and os.path.isfile(existing_path)):
            return False
        rel_path = save_image(
            placeholder_image(app["name"]),
            f"icons/{PLACEHOLDER_PREFIX}{slugify(app['name'])}.png",
        )
        if rel_path:
            app["theme_icon"] = ""
    if rel_path:
        app["icon"] = rel_path
    return is_placeholder(app)


def page_icon(app):
    """The icon the GUI shows: our glyph on a tile where the deck uses one."""
    glyph = deck_assets.glyph_for(app)
    if not glyph:
        path = os.path.join(BASE_DIR, app.get("icon") or "")
        return (QIcon(path) if app.get("icon") and os.path.exists(path)
                else QIcon())
    tile = QPixmap(176, 176)
    tile.fill(Qt.transparent)
    painter = QPainter(tile)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(Qt.NoPen)
    painter.setBrush(QColor("#1f2a36"))
    painter.drawRoundedRect(tile.rect(), 36, 36)
    QIcon(glyph).paint(painter, tile.rect().adjusted(26, 26, -26, -26))
    painter.end()
    return QIcon(tile)


def refresh_all_icons(apps):
    return sum(1 for app in apps if refresh_icon(app))


def run_systemctl(*args, timeout=3):
    try:
        return subprocess.run(
            ["systemctl", "--user", *args],
            capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return None


def _windows_pid():
    try:
        with open(PID_PATH, encoding="ascii") as handle:
            return int(handle.read().strip())
    except (OSError, ValueError):
        return None


def _windows_pid_alive(pid):
    if not pid or pid <= 0:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                         wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE,
                                                ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        code = wintypes.DWORD()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        kernel32.CloseHandle(handle)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    except Exception:
        return False


def _windows_mutex_exists():
    """Return True if the deckd daemon's named mutex exists."""
    try:
        import ctypes
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL,
                                        wintypes.LPCWSTR]
        kernel32.OpenMutexW.restype = wintypes.HANDLE
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenMutexW(
            0x00100000, False, "Local\\deckd_daemon_singleton")
        if handle:
            kernel32.CloseHandle(handle)
            return True
    except Exception:
        pass
    return False


def _windows_autostart_path():
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(
        appdata, "Microsoft", "Windows", "Start Menu", "Programs",
        "Startup", "deckd-autostart.vbs",
    )


def _windows_pythonw():
    exe = sys.executable
    if os.path.basename(exe).lower() == "python.exe":
        candidate = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.isfile(candidate):
            exe = candidate
    return exe


def windows_start_daemon():
    if _windows_mutex_exists():
        return True, ""
    script = os.path.join(BASE_DIR, "deck.py")
    if not os.path.isfile(script):
        return False, f"deck.py not found in {BASE_DIR}"
    try:
        os.remove(PID_PATH)
    except OSError:
        pass
    flags = (getattr(subprocess, "CREATE_NO_WINDOW", 0)
             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    try:
        with open(LOG_PATH, "ab") as log_handle:
            proc = subprocess.Popen(
                [_windows_pythonw(), script],
                cwd=BASE_DIR, stdin=subprocess.DEVNULL,
                stdout=log_handle, stderr=log_handle,
                creationflags=flags, close_fds=True,
            )
    except OSError as exc:
        return False, str(exc)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False, (f"deckd exited with code {proc.returncode} "
                           "(see deckd.log)")
        pid = _windows_pid()
        if pid and _windows_pid_alive(pid):
            return True, ""
        time.sleep(0.1)
    if _windows_mutex_exists():
        return True, ""
    if proc.poll() is None:
        try:
            proc.terminate()
        except OSError:
            pass
    return False, "deckd did not start within 5s (see deckd.log)"


def windows_stop_daemon():
    if not _windows_mutex_exists():
        try:
            os.remove(PID_PATH)
        except OSError:
            pass
        return True, ""
    pid = _windows_pid()
    if not pid or not _windows_pid_alive(pid):
        return False, "deckd is running but deckd.pid is missing or stale"
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                       capture_output=True, timeout=5,
                       creationflags=flags)
    except (OSError, subprocess.SubprocessError) as exc:
        return False, str(exc)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        if not _windows_pid_alive(pid) and not _windows_mutex_exists():
            break
        time.sleep(0.1)
    if _windows_pid_alive(pid) or _windows_mutex_exists():
        return False, "deckd process did not exit"
    try:
        os.remove(PID_PATH)
    except OSError:
        pass
    time.sleep(0.2)
    return True, ""


def windows_service_action(action):
    if action == "start":
        return windows_start_daemon()
    if action == "stop":
        return windows_stop_daemon()
    if action == "restart":
        ok, detail = windows_stop_daemon()
        if not ok:
            return False, detail
        return windows_start_daemon()
    return False, f"unknown action {action}"


def _vbs_quote(text):
    return '"' + str(text).replace('"', '""') + '"'


def windows_set_autostart(checked):
    path = _windows_autostart_path()
    if not checked:
        try:
            os.remove(path)
        except FileNotFoundError:
            return True, ""
        except OSError as exc:
            return False, str(exc)
        return True, ""
    script = os.path.join(BASE_DIR, "deck.py")
    python_exe = _windows_pythonw()
    cmdline = f"{_vbs_quote(python_exe)} {_vbs_quote(script)}"
    content = (
        "' deckd autostart - starts the deckd daemon hidden at logon.\n"
        'Set sh = CreateObject("WScript.Shell")\n'
        f"sh.CurrentDirectory = {_vbs_quote(BASE_DIR)}\n"
        f"sh.Run {_vbs_quote(cmdline)}, 0, False\n"
    )
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        # WSH reads ANSI or UTF-16LE-with-BOM reliably; UTF-8 can mangle paths.
        with open(path, "w", encoding="utf-16", newline="\r\n") as handle:
            handle.write(content)
    except OSError as exc:
        return False, str(exc)
    return True, ""


def service_status():
    if IS_WINDOWS:
        if not os.path.isfile(os.path.join(BASE_DIR, "deck.py")):
            return "not installed"
        return "running" if _windows_mutex_exists() else "stopped"
    if not os.path.exists(UNIT_PATH):
        return "not installed"
    result = run_systemctl("is-active", SERVICE)
    if result is None:
        return "stopped"
    return "running" if result.stdout.strip() == "active" else "stopped"


def service_enabled():
    if IS_WINDOWS:
        return os.path.exists(_windows_autostart_path())
    result = run_systemctl("is-enabled", SERVICE)
    if result is None or result.returncode != 0:
        return False
    return result.stdout.strip() == "enabled"


ORIGINAL = "_original"      # an entry's mapping as it was in the file


class ConfigError(OSError):
    """config.yaml is there but cannot be read: it must not be written over."""


def _raw_config():
    """The file as a mapping; {} only when there is no file yet."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as handle:
            raw = yaml.safe_load(handle)
    except FileNotFoundError:
        return {}
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f" on line {mark.line + 1}" if mark else ""
        raise ConfigError(f"config.yaml has a YAML error{where}.") from exc
    except (OSError, ValueError) as exc:
        reason = getattr(exc, "strerror", None) or "not UTF-8 text"
        raise ConfigError(f"config.yaml cannot be read ({reason}).") from exc
    if raw is None:
        return {}
    if not isinstance(raw, dict) or any(
            raw.get(key) is not None and not isinstance(raw[key], kind)
            for key, kind in (("apps", list), ("obs", dict), ("oled", dict))):
        raise ConfigError("config.yaml is not laid out as deckd expects.")
    return raw


def config_problem():
    """One sentence about why config.yaml cannot be used, or ""."""
    try:
        _raw_config()
    except ConfigError as exc:
        return str(exc)
    return ""


def _is_page(app):
    """The daemon's filter: entries it shows, and so the ones the GUI lists."""
    if not isinstance(app, dict) or not app.get("name"):
        return False
    action = str(app.get("action") or "")
    if action:
        return action in obs_client.ACTIONS
    return bool(str(app.get("command") or ""))


def read_config():
    port, baud, apps = DEFAULT_PORT, 250000, []
    obs = dict(obs_client.DEFAULT_SETTINGS)
    try:
        raw = _raw_config()
    except ConfigError:
        return port, baud, apps, obs
    port = str(raw.get("port") or port)
    try:
        baud = int(raw.get("baud", baud))
    except (TypeError, ValueError):
        pass
    obs = obs_client.normalize_settings(raw.get("obs"))
    for app in raw.get("apps") or []:
        if not _is_page(app):
            continue               # left in the file, see write_config
        entry = dict(app)          # keys the GUI does not edit survive a save
        entry.update({
            "name": str(app["name"]),
            "command": str(app.get("command") or ""),
            "action": str(app.get("action") or ""),
            "icon": str(app.get("icon") or ""),
            "theme_icon": str(app.get("theme_icon") or ""),
        })
        entry[ORIGINAL] = app
        apps.append(entry)
    return port, baud, apps, obs


def _mapping(value):
    return dict(value) if isinstance(value, dict) else {}


def read_oled():
    try:
        raw = _raw_config()
    except ConfigError:
        raw = {}
    return deck_assets.oled_settings(raw.get("oled"))


def _app_item(app):
    """An entry as it goes to disk: the original mapping plus what was edited."""
    original = app.get(ORIGINAL) or {}
    item = {key: value for key, value in original.items() if key in app}
    for key in ("name", "action", "command", "theme_icon", "icon"):
        value = app.get(key) or ""
        if value and (key not in original or str(original[key]) != value):
            item[key] = value
        elif not value and original.get(key) not in ("", None):
            item.pop(key, None)        # cleared in the GUI
    for key, value in app.items():
        if key not in item and key not in original and key != ORIGINAL \
                and value not in ("", None):
            item[key] = value
    return item


def write_config(port, baud, apps, obs, oled=None):
    """Update the keys the GUI owns and leave the rest of config.yaml alone.

    Raises OSError and writes nothing if the file there cannot be read.
    """
    data = _raw_config()
    # Entries the GUI does not list (an action from a newer version, a page
    # still without a command) go back where they were.
    unlisted = [(at, app) for at, app in enumerate(data.get("apps") or [])
                if not _is_page(app)]
    data["port"], data["baud"] = port, baud
    data["obs"] = dict(_mapping(data.get("obs")),
                       **obs_client.normalize_settings(obs))
    if oled is not None:
        data["oled"] = dict(_mapping(data.get("oled")), **oled)
    data["apps"] = [_app_item(app) for app in apps]
    for at, entry in unlisted:
        data["apps"].insert(at, entry)
    # The file holds the OBS password: private from the first byte, and replaced
    # in one step so the daemon never reads half of it. A symlinked config stays
    # a link; its target is replaced.
    path = os.path.realpath(CONFIG_PATH)
    temp = path + ".tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    with os.fdopen(os.open(temp, flags, 0o600), "w", encoding="utf-8") as handle:
        if hasattr(os, "fchmod"):
            os.fchmod(handle.fileno(), 0o600)
        handle.write("# deckd configuration\n")
        yaml.safe_dump(data, handle, sort_keys=False, allow_unicode=True,
                       default_flow_style=False, width=4096)
    os.replace(temp, path)


def choose_font():
    available = set(QFontDatabase().families())
    families = ("Inter", "Noto Sans", "Ubuntu", "Cantarell", "DejaVu Sans")
    if IS_WINDOWS:
        families = ("Segoe UI",) + families
    for family in families:
        if family in available:
            return family
    return QApplication.font().family()


def section_label(text):
    label = QLabel(text.upper())
    label.setObjectName("SectionLabel")
    font = label.font()
    font.setWeight(QFont.DemiBold)
    font.setLetterSpacing(QFont.AbsoluteSpacing, 0.8)
    label.setFont(font)
    return label


def repolish(widget):
    widget.style().unpolish(widget)
    widget.style().polish(widget)


def monospace_font(pixel_size=12):
    font = QFontDatabase.systemFont(QFontDatabase.FixedFont)
    font.setPixelSize(pixel_size)
    return font


class ElidedLabel(QLabel):
    """Single-line label that elides instead of stretching its parent."""

    def __init__(self, text="", parent=None):
        super().__init__("", parent)
        self._full_text = ""
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setText(text)

    def setText(self, text):
        self._full_text = str(text or "")
        self.setToolTip(self._full_text)
        self._refresh_text()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._refresh_text()

    def _refresh_text(self):
        metrics = QFontMetrics(self.font())
        width = max(0, self.width() - 2)
        shown = metrics.elidedText(self._full_text, Qt.ElideRight, width)
        super().setText(shown)


def _pil_from_pixmap(pixmap):
    """QPixmap -> RGBA Pillow image, or None when Pillow is unavailable."""
    if Image is None or pixmap is None or pixmap.isNull():
        return None
    image = pixmap.toImage().convertToFormat(QImage.Format_RGBA8888)
    width, height = image.width(), image.height()
    if width < 2 or height < 2:
        return None
    ptr = image.bits()
    ptr.setsize(image.byteCount())
    return Image.frombytes("RGBA", (width, height), bytes(ptr))


def _pixmap_from_pil(image):
    data = image.tobytes()
    qimage = QImage(
        data, image.width, image.height, image.width * 4,
        QImage.Format_RGBA8888).copy()
    return QPixmap.fromImage(qimage)


def _lens_point(x, y, width, height, strength, band, zoom=0.07):
    """Inverse-map one destination point through a smooth thick-lens field.

    The rim band compresses the backdrop toward the edge (the bevel), a
    gentle centre magnification makes the sheet read as a lens, and a very
    low-frequency swell keeps it liquid.  Everything is deliberately smooth:
    high-frequency ripple was what turned the dock mat into moire.
    """
    band = max(4.0, float(band))
    left = max(0.0, 1.0 - x / band)
    right = max(0.0, 1.0 - (width - 1 - x) / band)
    top = max(0.0, 1.0 - y / band)
    bottom = max(0.0, 1.0 - (height - 1 - y) / band)
    # Smoothstep: flat in the middle of the glass, steep at the lip.
    left = left * left * (3.0 - 2.0 * left)
    right = right * right * (3.0 - 2.0 * right)
    top = top * top * (3.0 - 2.0 * top)
    bottom = bottom * bottom * (3.0 - 2.0 * bottom)
    edge = max(left, right, top, bottom)
    dx = (right - left) * strength
    dy = (bottom - top) * strength

    # Thick glass magnifies slightly; sampling nearer the centre makes the
    # content behind the slab appear ~4% larger, like a real lens.
    cx = (width - 1) * 0.5
    cy = (height - 1) * 0.5
    sx = cx + (x - cx) * (1.0 - zoom)
    sy = cy + (y - cy) * (1.0 - zoom)

    # One slow swell across the sheet, weighted into the bevel so the
    # centre stays stable enough to read text through.
    u = x / max(1.0, width)
    v = y / max(1.0, height)
    sx += math.sin(v * math.pi * 1.6 + u * math.pi * 1.1 + 0.7) \
        * strength * 0.16 * edge
    sy += math.cos(u * math.pi * 1.3 + v * math.pi * 0.8 + 0.4) \
        * strength * 0.14 * edge
    return (min(width - 1.0, max(0.0, sx + dx)),
            min(height - 1.0, max(0.0, sy + dy)))


def warp_liquid_glass(pixmap, strength=9.0, band=18.0, blur=3.0, zoom=0.07):
    """Blur + edge-lens warp a backdrop snapshot for painted glass surfaces.

    Pillow warps a coarse mesh in C, which keeps this to a few milliseconds
    once per surface; the result is cached by GlassSurface.
    """
    image = _pil_from_pixmap(pixmap)
    if image is None:
        return pixmap
    width, height = image.size
    if blur > 0:
        image = image.filter(ImageFilter.GaussianBlur(blur))
    cols = max(10, min(72, width // 14))
    rows = max(4, min(28, height // 7))
    xs = [int(round(col * width / cols)) for col in range(cols + 1)]
    ys = [int(round(row * height / rows)) for row in range(rows + 1)]
    points = [
        [_lens_point(xs[c], ys[r], width, height, strength, band, zoom)
         for c in range(cols + 1)]
        for r in range(rows + 1)
    ]
    mesh = []
    for row in range(rows):
        for col in range(cols):
            box = (xs[col], ys[row], xs[col + 1], ys[row + 1])
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            quad = (
                *points[row][col],
                *points[row + 1][col],
                *points[row + 1][col + 1],
                *points[row][col + 1],
            )
            mesh.append((box, quad))
    try:
        warped = image.transform(
            (width, height), Image.Transform.MESH, mesh,
            resample=Image.Resampling.BILINEAR)
    except Exception:
        return pixmap
    return _pixmap_from_pil(warped)


def paint_liquid_desk(painter, rect, origin, radius=0.0):
    """A quiet studio desk mat: deep teal, soft light pools, fine grid.

    The grid gives the lens long straight lines to bend, so refraction is
    legible.  The old dot field and diagonal hatch were high-frequency and
    read as moire once tinted, so this keeps everything low-contrast and
    low-frequency.  `origin` is the surface's global top-left so the mat
    lines up across the status tray and the glass dock.
    """
    rect = QRectF(rect)
    if rect.width() < 2 or rect.height() < 2:
        return
    painter.save()
    painter.setRenderHint(QPainter.Antialiasing, True)
    path = QPainterPath()
    if radius > 0:
        path.addRoundedRect(rect, radius, radius)
    else:
        path.addRect(rect)
    painter.setClipPath(path)

    base = QLinearGradient(
        rect.left(), rect.top(), rect.left(), rect.bottom())
    base.setColorAt(0.0, QColor(32, 60, 68))
    base.setColorAt(0.48, QColor(18, 38, 47))
    base.setColorAt(1.0, QColor(8, 19, 26))
    painter.fillPath(path, base)

    # Three wide light pools, kept close to the deck's teal/lime/amber.
    teal = QRadialGradient(
        QPointF(rect.left() + rect.width() * 0.10,
                rect.bottom() + rect.height() * 0.7),
        max(120.0, rect.width() * 0.42))
    teal.setColorAt(0.0, QColor(58, 220, 214, 132))
    teal.setColorAt(0.55, QColor(58, 208, 210, 42))
    teal.setColorAt(1.0, QColor(58, 204, 206, 0))
    painter.fillPath(path, teal)

    lime = QRadialGradient(
        QPointF(rect.left() + rect.width() * 0.48,
                rect.bottom() + rect.height() * 0.5),
        max(100.0, rect.width() * 0.30))
    lime.setColorAt(0.0, QColor(174, 228, 114, 78))
    lime.setColorAt(0.6, QColor(174, 228, 114, 22))
    lime.setColorAt(1.0, QColor(170, 224, 112, 0))
    painter.fillPath(path, lime)

    amber = QRadialGradient(
        QPointF(rect.right() - rect.width() * 0.03,
                rect.bottom() + rect.height() * 0.35),
        max(70.0, rect.width() * 0.20))
    amber.setColorAt(0.0, QColor(255, 190, 122, 62))
    amber.setColorAt(0.55, QColor(255, 184, 112, 18))
    amber.setColorAt(1.0, QColor(255, 184, 112, 0))
    painter.fillPath(path, amber)

    # Fine instrument grid, snapped to half pixels for crisp hairlines.
    step = 26
    major = step * 5
    minor_color = QColor(160, 232, 234, 54)
    major_color = QColor(174, 242, 244, 102)
    start_x = rect.left() - (origin.x() % step)
    start_y = rect.top() - (origin.y() % step)
    painter.setRenderHint(QPainter.Antialiasing, False)
    y = start_y
    while y < rect.bottom():
        is_major = int(round((y - start_y) / step)) % 5 == 0
        painter.setPen(QPen(major_color if is_major else minor_color, 1.0))
        painter.drawLine(QPointF(rect.left(), y + 0.5),
                         QPointF(rect.right(), y + 0.5))
        y += step
    x = start_x
    while x < rect.right():
        is_major = int(round((x - start_x) / step)) % 5 == 0
        painter.setPen(QPen(major_color if is_major else minor_color, 1.0))
        painter.drawLine(QPointF(x + 0.5, rect.top()),
                         QPointF(x + 0.5, rect.bottom()))
        x += step

    # Registration dots only at major intersections: tiny, low-contrast
    # instrument marks rather than a dot screen.
    painter.setRenderHint(QPainter.Antialiasing, True)
    dot = QColor(180, 244, 246, 104)
    painter.setPen(Qt.NoPen)
    painter.setBrush(dot)
    y = start_y
    while y < rect.bottom():
        if int(round((y - start_y) / step)) % 5 == 0:
            x = start_x
            while x < rect.right():
                if int(round((x - start_x) / step)) % 5 == 0:
                    painter.drawEllipse(QPointF(x + 0.5, y + 0.5), 1.1, 1.1)
                x += step
        y += step
    painter.restore()


class GlassStatusBar(QStatusBar):
    """Status tray that paints the lit mat the glass dock refracts."""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        paint_liquid_desk(
            painter, QRectF(self.rect()), self.mapToGlobal(QPoint(0, 0)))
        # Let the mat rise out of the window background instead of ending
        # on a hard footer line; the dock still sees its own full mat.
        fade = QLinearGradient(0.0, 0.0, 0.0, max(18.0, self.height() * 0.30))
        fade.setColorAt(0.0, QColor(15, 19, 25, 228))
        fade.setColorAt(1.0, QColor(15, 19, 25, 0))
        painter.fillRect(self.rect(), fade)
        painter.end()


class GlassSurface(QFrame):
    """Painted liquid glass with real backdrop refraction.

    The widget paints a warped snapshot of whatever sits behind it, then a
    tint, a specular glint and a warm/cool hairline rim.  Qt has no backdrop
    filter, so the snapshot is the honest equivalent: it bends the actual
    pixels instead of only tinting them.
    """

    def __init__(self, parent=None, radius=16):
        super().__init__(parent)
        self._radius = radius
        self._source = None
        self._lens = None
        self._lens_key = None
        self._edge = None
        self._edge_key = None
        self._strength = 9.0
        self._band = 18.0
        self._blur = 3.0
        self._zoom = 0.07
        self._ambient = False
        self._hover = 0.0
        self._hover_lift = False
        self._hover_anim = None
        self.setAttribute(Qt.WA_StyledBackground, True)

    def enable_hover_lift(self):
        """Lift on hover by deepening the shadow, with zero layout shift.

        The capsule never moves or reflows the status bar; only the light
        around it changes, which reads as a small lift toward the viewer.
        """
        self._hover_lift = True
        self.setAttribute(Qt.WA_Hover, True)
        self._hover_anim = QVariantAnimation(self)
        self._hover_anim.setStartValue(0.0)
        self._hover_anim.setEndValue(1.0)
        self._hover_anim.setDuration(MOTION_FAST)
        self._hover_anim.setEasingCurve(enter_curve())
        self._hover_anim.valueChanged.connect(self._set_hover)

    def _set_hover(self, value):
        self._hover = float(value)
        effect = self.graphicsEffect()
        if isinstance(effect, QGraphicsDropShadowEffect):
            effect.setBlurRadius(18.0 + 11.0 * self._hover)
            effect.setOffset(0.0, 4.0 + 3.5 * self._hover)
            effect.setColor(QColor(0, 0, 0, int(120 + 42 * self._hover)))
        self.update()

    def refresh_hover(self):
        self._set_hover(self._hover)

    def _animate_hover(self, target):
        if not self._hover_lift or reduced_motion():
            return
        if self._hover_anim is None:
            return
        self._hover_anim.stop()
        self._hover_anim.setStartValue(self._hover)
        self._hover_anim.setEndValue(float(target))
        self._hover_anim.start()

    def enterEvent(self, event):
        super().enterEvent(event)
        self._animate_hover(1.0)

    def leaveEvent(self, event):
        super().leaveEvent(event)
        self._animate_hover(0.0)

    def stop_motion(self):
        if self._hover_anim is not None:
            self._hover_anim.stop()

    def set_radius(self, radius):
        self._radius = radius
        self._lens = None
        self.update()

    def set_refraction(self, pixmap, strength=None, band=None, blur=None,
                       zoom=None):
        """Use a backdrop snapshot (captured before this widget is shown)."""
        self._source = pixmap
        if strength is not None:
            self._strength = float(strength)
        if band is not None:
            self._band = float(band)
        if blur is not None:
            self._blur = float(blur)
        if zoom is not None:
            self._zoom = float(zoom)
        self._lens = None
        self._edge = None
        self.update()

    def set_ambient(self, enabled=True, strength=12.0, band=20.0, blur=1.4,
                    zoom=0.07):
        self._ambient = bool(enabled)
        self._strength = float(strength)
        self._band = float(band)
        self._blur = float(blur)
        self._zoom = float(zoom)
        self._lens = None
        self.update()

    def _lens_pixmap(self):
        size = self.size()
        if size.width() < 2 or size.height() < 2:
            return None
        key = (size.width(), size.height(), self._strength, self._band,
               self._blur, self._zoom, id(self._source), self._ambient)
        if self._lens is not None and self._lens_key == key:
            return self._lens
        if self._source is not None:
            source = self._source
            if source.size() != size:
                source = source.scaled(
                    size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        elif self._ambient:
            source = QPixmap(size)
            source.fill(Qt.transparent)
            painter = QPainter(source)
            paint_liquid_desk(
                painter, QRectF(0, 0, size.width(), size.height()),
                self.mapToGlobal(QPoint(0, 0)), self._radius)
            painter.end()
        else:
            source = None
        if source is None or source.isNull():
            self._lens = None
            return None
        self._lens = warp_liquid_glass(
            source, self._strength, self._band, self._blur, self._zoom)
        # A sharper, stronger warp for the rim band.  Drawing it inside a
        # ring on top of the soft body produces the characteristic bevel:
        # detail visibly bends as it enters the edge of the glass.
        self._edge = warp_liquid_glass(
            source, self._strength * 1.9, self._band * 0.9,
            max(0.5, self._blur * 0.4), self._zoom)
        self._lens_key = key
        self._edge_key = key
        return self._lens

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._lens = None
        self._edge = None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if rect.width() <= 2 or rect.height() <= 2:
            return
        radius = self._radius
        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        hover = self._hover

        lens = self._lens_pixmap()
        if lens is not None:
            painter.save()
            painter.setClipPath(path)
            painter.drawPixmap(0, 0, lens)
            painter.restore()

        # Tint: light enough to let the bent backdrop read through, darker
        # toward the bottom so labels stay legible over busy content.
        tint = QLinearGradient(
            rect.left(), rect.top(), rect.left(), rect.bottom())
        tint.setColorAt(0.0, QColor(30, 51, 60, 30))
        tint.setColorAt(0.55, QColor(13, 27, 36, 74))
        tint.setColorAt(1.0, QColor(6, 13, 19, 116))
        painter.setClipPath(path)
        painter.fillPath(path, tint)

        # Thickness: darken the sides slightly so the sheet has volume,
        # then shadow under the top lip.
        sides = QLinearGradient(
            rect.left(), 0, rect.right(), 0)
        sides.setColorAt(0.0, QColor(0, 0, 0, 52))
        sides.setColorAt(0.05, QColor(0, 0, 0, 0))
        sides.setColorAt(0.95, QColor(0, 0, 0, 0))
        sides.setColorAt(1.0, QColor(0, 0, 0, 60))
        painter.fillPath(path, sides)

        # Soft bevel bloom inside the perimeter: a thick polished lip,
        # bright at the top and fading around the sides.  This is the
        # layer that makes the capsule feel like a solid slab of glass.
        bevel_inset = min(9.0, rect.height() * 0.16, rect.width() * 0.05)
        if bevel_inset > 2.0:
            bevel_outer = rect.adjusted(1.0, 1.0, -1.0, -1.0)
            bevel_inner = rect.adjusted(
                bevel_inset, bevel_inset, -bevel_inset, -bevel_inset)
            if bevel_inner.width() > 2 and bevel_inner.height() > 2:
                bevel_path = QPainterPath()
                bevel_path.addRoundedRect(
                    bevel_outer, max(1.0, radius - 1.0),
                    max(1.0, radius - 1.0))
                hole = QPainterPath()
                hole.addRoundedRect(
                    bevel_inner, max(1.0, radius - bevel_inset),
                    max(1.0, radius - bevel_inset))
                bevel_path = bevel_path.subtracted(hole)
                bevel = QLinearGradient(
                    rect.left(), rect.top(), rect.left(), rect.bottom())
                bevel.setColorAt(0.0, QColor(240, 253, 255, 84))
                bevel.setColorAt(0.42, QColor(220, 248, 255, 22))
                bevel.setColorAt(1.0, QColor(220, 248, 255, 4))
                painter.fillPath(bevel_path, bevel)

        inner_shadow = QLinearGradient(
            rect.left(), rect.top(),
            rect.left(), rect.top() + max(9.0, rect.height() * 0.38))
        inner_shadow.setColorAt(0.0, QColor(0, 0, 0, 96))
        inner_shadow.setColorAt(1.0, QColor(0, 0, 0, 0))
        painter.fillPath(path, inner_shadow)

        # Sharp bevel ring: the same backdrop with a stronger, shallower
        # warp, so details visibly bend as they cross the lip.  Painted
        # above the tint/shadow so the refracted detail stays bright.
        if self._edge is not None and self._edge_key == self._lens_key:
            inset = min(8.0, rect.height() * 0.18, rect.width() * 0.06)
            inner_rect = rect.adjusted(inset, inset, -inset, -inset)
            if inner_rect.width() > 2 and inner_rect.height() > 2:
                inner = QPainterPath()
                inner.addRoundedRect(
                    inner_rect, max(1.0, radius - inset),
                    max(1.0, radius - inset))
                ring = QPainterPath()
                ring.addRoundedRect(rect, radius, radius)
                ring = ring.subtracted(inner)
                painter.save()
                painter.setClipPath(ring)
                painter.setOpacity(0.70)
                painter.drawPixmap(0, 0, self._edge)
                painter.restore()

        painter.setClipPath(path)

        bounce = QLinearGradient(
            rect.left(), rect.bottom() - max(7.0, rect.height() * 0.26),
            rect.left(), rect.bottom())
        bounce.setColorAt(0.0, QColor(150, 235, 228, 0))
        bounce.setColorAt(1.0, QColor(150, 235, 228, 26 + int(14 * hover)))
        painter.fillPath(path, bounce)

        # Bright thinned band just under the top lip: glass thickness.
        lip_bloom = QLinearGradient(
            rect.left(), rect.top(), rect.left(),
            rect.top() + max(6.0, rect.height() * 0.16))
        lip_bloom.setColorAt(0.0, QColor(230, 250, 255, 30))
        lip_bloom.setColorAt(1.0, QColor(230, 250, 255, 0))
        painter.fillPath(path, lip_bloom)

        # Broad specular bloom from the upper left and a soft diagonal
        # sheen; the bright lip is what makes the sheet read as glass.
        glint = QRadialGradient(
            QPointF(rect.left() + rect.width() * 0.20, rect.top() + 2),
            max(80.0, rect.width() * 0.48))
        glint.setColorAt(0.0, QColor(255, 255, 255, 44 + int(14 * hover)))
        glint.setColorAt(0.40, QColor(255, 255, 255, 14))
        glint.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillPath(path, glint)

        sheen = QLinearGradient(
            rect.left(), rect.top(),
            rect.left() + rect.width() * 0.55,
            rect.top() + rect.height() * 0.75)
        sheen.setColorAt(0.0, QColor(255, 255, 255, 24))
        sheen.setColorAt(0.55, QColor(255, 255, 255, 6))
        sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.fillPath(path, sheen)

        warm = QRadialGradient(
            QPointF(rect.left() + rect.width() * 0.10, rect.top() + 4),
            max(60.0, rect.width() * 0.36))
        warm.setColorAt(0.0, QColor(255, 206, 164, 16))
        warm.setColorAt(1.0, QColor(255, 206, 164, 0))
        painter.fillPath(path, warm)

        cool = QRadialGradient(
            QPointF(rect.right() - 6, rect.bottom() - 6),
            max(60.0, rect.width() * 0.32))
        cool.setColorAt(0.0, QColor(130, 206, 255, 20))
        cool.setColorAt(1.0, QColor(130, 206, 255, 0))
        painter.fillPath(path, cool)

        painter.setClipping(False)

        # Frosted outer rim band: a few pixels of polished edge that
        # separate the lens from the mat at a glance.
        rim_band = min(3.0, rect.height() * 0.06)
        if rim_band > 1.0:
            band_outer = QPainterPath()
            band_outer.addRoundedRect(rect, radius, radius)
            band_inner = QPainterPath()
            band_inner.addRoundedRect(
                rect.adjusted(rim_band, rim_band, -rim_band, -rim_band),
                max(1.0, radius - rim_band), max(1.0, radius - rim_band))
            band_path = band_outer.subtracted(band_inner)
            band = QLinearGradient(
                rect.left(), rect.top(), rect.left(), rect.bottom())
            band.setColorAt(0.0, QColor(255, 255, 255, 84))
            band.setColorAt(0.5, QColor(214, 246, 255, 30))
            band.setColorAt(1.0, QColor(216, 250, 255, 46))
            painter.fillPath(band_path, band)

        # Inner lip line a few pixels in: the second, softer edge that
        # makes the capsule read as a thick slab instead of an outline.
        lip_rect = rect.adjusted(4.0, 4.0, -4.0, -4.0)
        if lip_rect.width() > 6 and lip_rect.height() > 6:
            lip_path = QPainterPath()
            lip_path.addRoundedRect(
                lip_rect, max(1.0, radius - 4.0),
                max(1.0, radius - 4.0))
            lip = QLinearGradient(lip_rect.topLeft(), lip_rect.bottomLeft())
            lip.setColorAt(0.0, QColor(255, 255, 255, 96))
            lip.setColorAt(0.4, QColor(255, 255, 255, 24))
            lip.setColorAt(1.0, QColor(255, 255, 255, 10))
            painter.setPen(QPen(lip, 0.9))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(lip_path)

        # Chromatic fringe just inside the lip: cool on the top/left,
        # warm on the bottom/right.  Low alpha keeps it a lens hint.
        fringe_rect = rect.adjusted(2.0, 2.0, -2.0, -2.0)
        if fringe_rect.width() > 4 and fringe_rect.height() > 4:
            fringe_path = QPainterPath()
            fringe_path.addRoundedRect(
                fringe_rect, max(1.0, radius - 2.0),
                max(1.0, radius - 2.0))
            fringe = QLinearGradient(
                fringe_rect.topLeft(), fringe_rect.bottomRight())
            fringe.setColorAt(0.0, QColor(120, 230, 255, 82))
            fringe.setColorAt(0.45, QColor(120, 230, 255, 0))
            fringe.setColorAt(0.55, QColor(255, 178, 120, 0))
            fringe.setColorAt(1.0, QColor(255, 178, 120, 68))
            painter.setPen(QPen(fringe, 1.2))
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(fringe_path)

        # Bright top lip plus a fainter full rim.
        pad = min(radius * 0.75, rect.width() * 0.2)
        top_spec = QLinearGradient(
            rect.left() + pad, 0, rect.right() - pad, 0)
        top_spec.setColorAt(0.0, QColor(255, 255, 255, 0))
        top_spec.setColorAt(0.16,
                            QColor(255, 255, 255, 170 + int(35 * hover)))
        top_spec.setColorAt(0.55, QColor(255, 255, 255, 96))
        top_spec.setColorAt(1.0, QColor(255, 255, 255, 0))
        painter.setPen(QPen(top_spec, 1.3))
        painter.drawLine(
            QPointF(rect.left() + pad, rect.top() + 0.6),
            QPointF(rect.right() - pad, rect.top() + 0.6))

        rim = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        rim.setColorAt(0.0, QColor(255, 255, 255, 150))
        rim.setColorAt(0.30, QColor(214, 242, 255, 64))
        rim.setColorAt(0.72, QColor(150, 214, 255, 34))
        rim.setColorAt(1.0, QColor(188, 238, 255, 76))
        painter.setPen(QPen(rim, 1.0))
        painter.setBrush(Qt.NoBrush)
        painter.drawRoundedRect(rect, radius, radius)
        painter.end()


class StatusDot(QWidget):
    """Tiny service state dot with a color tween and running pulse."""

    COLORS = {
        "running": QColor("#59e3a4"),
        "stopped": QColor("#ff8f8f"),
        "not-installed": QColor("#8b9bad"),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(16, 16)
        self._state = "none"
        self._color = QColor(self.COLORS["not-installed"])
        self._pulse = 0.0
        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setStartValue(0.0)
        self._pulse_anim.setEndValue(1.0)
        self._pulse_anim.setDuration(1300)
        self._pulse_anim.setLoopCount(-1)
        self._pulse_anim.setEasingCurve(QEasingCurve(QEasingCurve.InOutSine))
        self._pulse_anim.valueChanged.connect(self._set_pulse)
        self._color_anim = QVariantAnimation(self)
        self._color_anim.setDuration(MOTION_FAST)
        self._color_anim.setEasingCurve(enter_curve())
        self._color_anim.valueChanged.connect(self._set_color)

    def set_state(self, state):
        key = str(state or "").replace(" ", "-")
        if key == self._state:
            return
        self._state = key
        target = QColor(self.COLORS.get(key, self.COLORS["not-installed"]))
        self._color_anim.stop()
        if reduced_motion():
            self._color = target
        else:
            self._color_anim.setStartValue(QColor(self._color))
            self._color_anim.setEndValue(target)
            self._color_anim.start()
        if key == "running" and not reduced_motion():
            if self._pulse_anim.state() != QAbstractAnimation.Running:
                self._pulse_anim.start()
        else:
            self._pulse_anim.stop()
            self._pulse = 0.0
        self.update()

    def stop(self):
        self._pulse_anim.stop()
        self._color_anim.stop()

    def _set_pulse(self, value):
        self._pulse = float(value)
        self.update()

    def _set_color(self, value):
        self._color = QColor(value)
        self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        center = QPointF(self.width() / 2.0, self.height() / 2.0)
        if self._state == "running":
            ring = QColor(self._color)
            ring.setAlpha(int(78 * (1.0 - self._pulse)))
            painter.setPen(Qt.NoPen)
            painter.setBrush(ring)
            radius = 3.6 + 4.2 * self._pulse
            painter.drawEllipse(center, radius, radius)
        painter.setPen(Qt.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(center, 3.5, 3.5)


class ToastCard(GlassSurface):
    """The visible glass slab inside a Toast; owns the shadow."""

    def __init__(self, parent=None):
        super().__init__(parent, radius=16)
        self.setObjectName("GlassToast")
        self._kind = "success"
        self._progress = 1.0
        self._accent = QColor(ACCENT_COLOR)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

        self.message = QLabel("")
        self.message.setObjectName("ToastMessage")
        self.message.setWordWrap(True)
        self.message.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(34, 12, 18, 16)
        layout.setSpacing(0)
        layout.addWidget(self.message)

        self.shadow = QGraphicsDropShadowEffect(self)
        self.shadow.setBlurRadius(28)
        self.shadow.setOffset(0, 8)
        self.shadow.setColor(QColor(0, 0, 0, 145))
        self.setGraphicsEffect(self.shadow)

    def set_kind(self, kind):
        self._kind = kind
        self._accent = QColor({
            "success": ACCENT_COLOR,
            "info": "#9ecbff",
            "warning": "#f6ad55",
        }.get(kind, ACCENT_COLOR))
        self.setProperty("kind", kind)
        repolish(self)
        self.update()

    def set_progress(self, value):
        self._progress = max(0.0, min(1.0, float(value)))
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        color = self._accent
        margin = 18.0
        line_y = self.height() - 7.5
        full = self.width() - margin * 2
        if full > 4:
            track = QColor(color)
            track.setAlpha(34)
            painter.setPen(QPen(track, 3.0, Qt.SolidLine, Qt.RoundCap))
            painter.drawLine(QPointF(margin, line_y),
                             QPointF(margin + full, line_y))
            if self._progress > 0.0:
                fill = QColor(color)
                fill.setAlpha(168)
                painter.setPen(QPen(fill, 3.0, Qt.SolidLine, Qt.RoundCap))
                painter.drawLine(QPointF(margin, line_y),
                                 QPointF(margin + full * self._progress, line_y))
        dot = QColor(color)
        dot.setAlpha(235)
        painter.setPen(Qt.NoPen)
        painter.setBrush(dot)
        painter.drawEllipse(QPointF(19.0, self.height() / 2.0), 3.5, 3.5)


class Toast(QWidget):
    """Transient glass notification: fade + lift, timer, hover pause."""

    def __init__(self, parent, message, kind="success", duration=3000,
                 max_width=420):
        super().__init__(parent)
        self._duration = max(1400, int(duration))
        self._remaining = self._duration
        self._kind = kind
        self._dismissing = False
        self._closed = False
        self._on_closed = None
        self._effect = None
        self._fade_anim = None
        self._pos_anim = None
        self._target = QPoint()

        self.card = ToastCard(self)
        self.card.set_kind(kind)
        self.card.message.setText(message)
        self._layout_card(message, max_width)
        self.hide()

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.dismiss)
        self._elapsed = QElapsedTimer()

        self._progress_anim = QVariantAnimation(self)
        self._progress_anim.setStartValue(1.0)
        self._progress_anim.setEndValue(0.0)
        self._progress_anim.setDuration(self._duration)
        self._progress_anim.setEasingCurve(QEasingCurve(QEasingCurve.Linear))
        self._progress_anim.valueChanged.connect(self._on_progress)

    def _layout_card(self, message, max_width):
        max_text = max(160, int(max_width) - 52)
        # The toast label gets its font from QLabel#ToastMessage, which is
        # only applied on polish.  Measure with that font or the card is
        # sized for the wrong (smaller) text and clips wrapped lines.
        self.card.ensurePolished()
        self.card.message.ensurePolished()
        label = self.card.message
        metrics = QFontMetrics(label.font())
        unwrapped = metrics.boundingRect(message).width()
        text_width = min(max_text, max(190, unwrapped + 4))
        label.setFixedWidth(text_width)
        wrapped = metrics.boundingRect(
            QRect(0, 0, text_width, 4000), Qt.TextWordWrap, message)
        text_height = max(metrics.height(), wrapped.height()) + 2
        card_width = max(286, text_width + 52)
        card_height = max(46, text_height + 28)
        self.setFixedSize(card_width + 16, card_height + 24)
        self.card.setGeometry(8, 4, card_width, card_height)

    def matches(self, message, kind):
        return not self._dismissing and self._kind == kind \
            and self.card.message.text() == message

    def _refraction_crop(self, rect):
        """Grab bare app pixels behind *rect*, with all toasts hidden."""
        parent = self.parentWidget()
        if parent is None:
            return None
        window = parent.window()
        grab = getattr(window, "_grab_toast_backdrop", None)
        shot = grab(rect) if callable(grab) else parent.grab(rect)
        if shot.isNull():
            return None
        crop = shot.copy(8, 4, self.card.width(), self.card.height())
        return None if crop.isNull() else crop

    def _refresh_refraction(self, rect, configure=False):
        crop = self._refraction_crop(rect)
        if crop is None:
            return
        if configure:
            self.card.set_refraction(
                crop, strength=28.0, band=18.0, blur=1.4, zoom=0.15)
        else:
            # Keep the lens settings; just update the backdrop after the
            # toast settles into a different stack slot.
            self.card.set_refraction(crop)

    def enter(self, target):
        self._target = QPoint(target)
        # Snapshot the real content behind the slab before it is shown.  The
        # card bends those pixels, so the toast refracts the app instead of
        # merely tinting it.
        if self.card._source is None:
            self._refresh_refraction(
                QRect(QPoint(target), self.size()), configure=True)
        self.move(target.x(), target.y() - 12)
        self.show()
        self.raise_()
        self._elapsed.start()
        self._timer.start(self._duration)
        self._progress_anim.stop()
        self._progress_anim.setDuration(self._duration)
        self.card.set_progress(1.0)
        self._progress_anim.start()
        if reduced_motion():
            self.move(target)
            return
        self._start_fade(0.0, 1.0, MOTION_ENTER, clear_after=True)
        self._start_move(QPoint(target), MOTION_ENTER, spring_curve())

    def move_to(self, target, animate=True):
        target = QPoint(target)
        shifted = target != self._target
        self._target = target
        if shifted and self.card._source is not None and not self._dismissing:
            # Stacking pushes older toasts onto new background pixels; refresh
            # the snapshot so they refract what is actually behind them now.
            self._refresh_refraction(QRect(target, self.size()))
        if not animate or reduced_motion() or self._dismissing:
            self.move(target)
            return
        self._start_move(target, MOTION_FAST, enter_curve())

    def restart(self, duration):
        if self._dismissing:
            return False
        self._duration = max(1400, int(duration))
        self._remaining = self._duration
        self._elapsed.restart()
        self._timer.start(self._duration)
        self._progress_anim.stop()
        self._progress_anim.setDuration(self._duration)
        self.card.set_progress(1.0)
        self._progress_anim.start()
        return True

    def dismiss(self):
        if self._dismissing or self._closed:
            return
        self._dismissing = True
        self._timer.stop()
        self._progress_anim.stop()
        if self._pos_anim is not None:
            self._pos_anim.stop()
        if reduced_motion() or not self.isVisible():
            self._finish_close()
            return
        current = 1.0
        effect = self.graphicsEffect()
        if isinstance(effect, QGraphicsOpacityEffect):
            current = effect.opacity()
        fade = self._start_fade(current, 0.0, MOTION_EXIT,
                                clear_after=False)
        self._start_move(QPoint(self.x(), self.y() - 8), MOTION_EXIT,
                         exit_curve())
        if fade is not None:
            fade.finished.connect(self._finish_close)

    def _on_progress(self, value):
        self.card.set_progress(float(value))

    def _start_fade(self, start, end, duration, clear_after):
        effect = self._effect
        if effect is None or self.graphicsEffect() is not effect:
            old = self._effect
            if old is not None:
                try:
                    old.deleteLater()
                except RuntimeError:
                    pass
            effect = QGraphicsOpacityEffect(self)
            self.setGraphicsEffect(effect)
            self._effect = effect
        effect.setOpacity(start)
        if self._fade_anim is not None:
            self._fade_anim.stop()
            self._fade_anim.deleteLater()
        animation = QPropertyAnimation(effect, b"opacity", self)
        animation.setDuration(duration)
        animation.setStartValue(start)
        animation.setEndValue(end)
        animation.setEasingCurve(
            enter_curve() if end >= start else exit_curve())
        if clear_after:
            animation.finished.connect(self._clear_effect)
        self._fade_anim = animation
        animation.start()
        return animation

    def _clear_effect(self):
        try:
            if self._effect is not None \
                    and self.graphicsEffect() is self._effect:
                self.setGraphicsEffect(None)
        except RuntimeError:
            pass
        self._effect = None
        self._fade_anim = None

    def _start_move(self, target, duration, easing):
        if self._pos_anim is not None:
            self._pos_anim.stop()
            self._pos_anim.deleteLater()
        animation = QPropertyAnimation(self, b"pos", self)
        animation.setDuration(duration)
        animation.setStartValue(self.pos())
        animation.setEndValue(QPoint(target))
        animation.setEasingCurve(easing)
        self._pos_anim = animation
        animation.start()

    def _finish_close(self):
        if self._closed:
            return
        self._closed = True
        self._timer.stop()
        self._progress_anim.stop()
        if self._fade_anim is not None:
            self._fade_anim.stop()
        if self._pos_anim is not None:
            self._pos_anim.stop()
        try:
            self.setGraphicsEffect(None)
        except RuntimeError:
            pass
        self._effect = None
        self.hide()
        callback = self._on_closed
        self._on_closed = None
        if callback is not None:
            callback()
        self.deleteLater()

    def enterEvent(self, event):
        super().enterEvent(event)
        if self._dismissing:
            return
        if self._timer.isActive():
            # Keep the auto-dismiss delay and the progress line in sync.
            self._remaining = max(
                700, int(self._duration *
                         float(self._progress_anim.currentValue())))
            self._timer.stop()
        if self._progress_anim.state() == QAbstractAnimation.Running:
            self._progress_anim.pause()

    def leaveEvent(self, event):
        super().leaveEvent(event)
        if self._dismissing:
            return
        self._timer.start(max(900, int(self._remaining)))
        if self._progress_anim.state() == QAbstractAnimation.Paused:
            self._progress_anim.resume()

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.dismiss()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class ObsChip(QPushButton):
    """OBS chip with a state flash ring and a live pulse dot."""

    ACCENTS = {
        "recording": QColor("#ff8f8f"),
        "streaming": QColor("#9ecbff"),
        "paused": QColor("#f6ad55"),
    }

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._mode = "offline"
        self._flash = 0.0
        self._pulse = 0.0
        self._flash_anim = QVariantAnimation(self)
        self._flash_anim.setStartValue(1.0)
        self._flash_anim.setEndValue(0.0)
        self._flash_anim.setDuration(360)
        self._flash_anim.setEasingCurve(QEasingCurve(QEasingCurve.OutCubic))
        self._flash_anim.valueChanged.connect(self._set_flash)
        self._pulse_anim = QVariantAnimation(self)
        self._pulse_anim.setStartValue(0.0)
        self._pulse_anim.setEndValue(1.0)
        self._pulse_anim.setDuration(1300)
        self._pulse_anim.setLoopCount(-1)
        self._pulse_anim.setEasingCurve(QEasingCurve(QEasingCurve.InOutSine))
        self._pulse_anim.valueChanged.connect(self._set_pulse)

    def set_mode(self, mode):
        if mode == self._mode:
            return
        self._mode = mode
        live = mode in ("recording", "streaming", "paused")
        self.setProperty("state", mode)
        self.setProperty("live", bool(live))
        repolish(self)
        self._flash_anim.stop()
        self._flash = 0.0
        if not reduced_motion():
            self._flash_anim.start()
        if mode in ("recording", "streaming") and not reduced_motion():
            if self._pulse_anim.state() != QAbstractAnimation.Running:
                self._pulse_anim.start()
        else:
            self._pulse_anim.stop()
            self._pulse = 0.0
        self.update()

    def _set_flash(self, value):
        self._flash = float(value)
        self.update()

    def _set_pulse(self, value):
        self._pulse = float(value)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        accent = self.ACCENTS.get(self._mode)
        if accent is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        if self._flash > 0.001:
            ring = QColor(accent)
            ring.setAlpha(int(105 * self._flash))
            painter.setPen(QPen(ring, 1.4))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 9, 9)
        center = QPointF(13.0, self.height() / 2.0)
        if self._mode in ("recording", "streaming"):
            halo = QColor(accent)
            halo.setAlpha(int(76 * (1.0 - self._pulse)))
            painter.setPen(Qt.NoPen)
            painter.setBrush(halo)
            radius = 3.4 + 4.4 * self._pulse
            painter.drawEllipse(center, radius, radius)
        painter.setPen(Qt.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(center, 3.4, 3.4)


class ObsCard(QFrame):
    """OBS action card with a slow border beam while live."""

    ACCENTS = {
        "recording": QColor("#ff8f8f"),
        "streaming": QColor("#9ecbff"),
    }

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mode = "offline"
        self._angle = 0.0
        self._beam = QVariantAnimation(self)
        self._beam.setStartValue(0.0)
        self._beam.setEndValue(360.0)
        self._beam.setDuration(7200)
        self._beam.setLoopCount(-1)
        self._beam.setEasingCurve(QEasingCurve(QEasingCurve.Linear))
        self._beam.valueChanged.connect(self._set_angle)

    def set_mode(self, mode):
        if mode == self._mode:
            return
        self._mode = mode
        if mode in ("recording", "streaming") and not reduced_motion():
            if self._beam.state() != QAbstractAnimation.Running:
                self._beam.start()
        else:
            self._beam.stop()
            self._angle = 0.0
        self.update()

    def _set_angle(self, value):
        self._angle = float(value)
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        accent = self.ACCENTS.get(self._mode)
        if accent is None:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0)
        if rect.width() <= 4 or rect.height() <= 4:
            return
        path = QPainterPath()
        path.addRoundedRect(rect, 12, 12)
        gradient = QConicalGradient(rect.center(), self._angle)
        beam = QColor(accent)
        beam.setAlpha(150)
        clear = QColor(accent)
        clear.setAlpha(0)
        gradient.setColorAt(0.0, beam)
        gradient.setColorAt(0.055, clear)
        gradient.setColorAt(0.5, clear)
        gradient.setColorAt(0.995, clear)
        painter.setPen(QPen(gradient, 1.3))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)


class AppList(QListWidget):
    """App list whose selected row fades/glows in instead of snapping."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.selection_glow = 1.0
        self._glow_anim = QVariantAnimation(self)
        self._glow_anim.setStartValue(0.0)
        self._glow_anim.setEndValue(1.0)
        self._glow_anim.setDuration(MOTION_FAST)
        self._glow_anim.setEasingCurve(enter_curve())
        self._glow_anim.valueChanged.connect(self._set_glow)
        self.currentRowChanged.connect(self._animate_selection)

    def _animate_selection(self, *_args):
        if reduced_motion():
            self.selection_glow = 1.0
            self.viewport().update()
            return
        self._glow_anim.stop()
        self._glow_anim.start()

    def _set_glow(self, value):
        self.selection_glow = float(value)
        self.viewport().update()


class PressFeedback(QObject):
    """Tiny press dim for buttons; no geometry/layout animation."""

    def __init__(self, button):
        super().__init__(button)
        self.button = button
        self._effect = None
        self._anim = None
        self._pressed = False
        button.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is not self.button:
            return False
        event_type = event.type()
        if event_type == QEvent.MouseButtonPress \
                and event.button() == Qt.LeftButton:
            if self.button.isEnabled():
                self._pressed = True
                self._animate(0.78, MOTION_MICRO, False)
        elif event_type in (QEvent.MouseButtonRelease, QEvent.Leave,
                            QEvent.FocusOut, QEvent.Hide):
            if self._pressed:
                self._pressed = False
                self._animate(1.0, MOTION_FAST, True)
        return False

    def _animate(self, target, duration, clear_after):
        if reduced_motion():
            if clear_after:
                self._clear()
            return
        effect = self._effect
        if effect is None:
            effect = QGraphicsOpacityEffect(self.button)
            effect.setOpacity(1.0)
            self.button.setGraphicsEffect(effect)
            self._effect = effect
        elif self.button.graphicsEffect() is not effect:
            return
        if self._anim is not None:
            self._anim.stop()
            self._anim.deleteLater()
        animation = QPropertyAnimation(effect, b"opacity", self)
        animation.setDuration(duration)
        animation.setStartValue(effect.opacity())
        animation.setEndValue(target)
        animation.setEasingCurve(
            enter_curve() if target >= effect.opacity() else exit_curve())
        if clear_after:
            animation.finished.connect(self._clear)
        self._anim = animation
        animation.start()

    def _clear(self):
        animation = self._anim
        self._anim = None
        if animation is not None:
            animation.deleteLater()
        try:
            if self._effect is not None \
                    and self.button.graphicsEffect() is self._effect:
                self.button.setGraphicsEffect(None)
        except RuntimeError:
            pass
        self._effect = None


def install_press_feedback(button):
    if getattr(button, "_press_feedback", None) is None:
        button._press_feedback = PressFeedback(button)
    return button._press_feedback


def fmt_clock(seconds):
    seconds = max(0, int(seconds or 0))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def obs_mode(status):
    if not status.get("connected"):
        return "offline"
    if status.get("paused"):
        return "paused"
    if status.get("recording"):
        return "recording"
    if status.get("streaming"):
        return "streaming"
    return "ready"


def obs_chip_text(status):
    mode = obs_mode(status)
    if mode == "offline":
        return "OBS · offline"
    if mode == "paused":
        return f"OBS · PAUSED {fmt_clock(status.get('record_seconds'))}"
    if mode == "recording":
        return f"OBS · REC {fmt_clock(status.get('record_seconds'))}"
    if mode == "streaming":
        return f"OBS · LIVE {fmt_clock(status.get('stream_seconds'))}"
    return "OBS · ready"


def obs_detail_text(status):
    if not status.get("connected"):
        return "OBS offline"
    bits = []
    if status.get("recording"):
        label = "PAUSED" if status.get("paused") else "REC"
        bits.append(f"{label} {fmt_clock(status.get('record_seconds'))}")
    elif status.get("paused"):
        bits.append("PAUSED")
    if status.get("streaming"):
        bits.append(f"LIVE {fmt_clock(status.get('stream_seconds'))}")
    if status.get("virtual_cam"):
        bits.append("CAM")
    return "  ·  ".join(bits) or "OBS ready"


def obs_tooltip(status, settings):
    lines = ["OBS WebSocket: {}:{}".format(settings.get("host"),
                                           settings.get("port"))]
    if status.get("connected"):
        lines.append(obs_detail_text(status))
    else:
        lines.append("Not connected")
        error = str(status.get("error") or "").strip()
        if error:
            lines.append(error)
    lines.append("Click to configure OBS")
    return "\n".join(lines)


class AppDelegate(QStyledItemDelegate):
    """Two-line app row with icon, command/action, and a small badge."""

    ROW_HEIGHT = 72

    def sizeHint(self, option, index):
        return QSize(0, self.ROW_HEIGHT)

    def paint(self, painter, option, index):
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)

        rect = option.rect.adjusted(0, 2, 0, -2)
        selected = bool(option.state & QStyle.State_Selected)
        hovered = bool(option.state & QStyle.State_MouseOver)
        glow = 1.0
        if selected:
            view = option.widget
            glow = float(getattr(view, "selection_glow", 1.0))
            glow = max(0.0, min(1.0, glow))
        if selected:
            background = mix_color(QColor("#141c25"), QColor("#1a2733"), glow)
            border = mix_color(QColor("#243441"), QColor("#34505c"), glow)
        elif hovered:
            background = QColor("#161e27")
            border = QColor("#1f2a36")
        else:
            background = QColor("#121821")
            border = QColor("#1f2a36")
        painter.setPen(QPen(border, 1))
        painter.setBrush(background)
        painter.drawRoundedRect(rect, 11, 11)

        if selected:
            accent = QColor("#4fd1c5")
            accent.setAlpha(int(120 + 135 * glow))
            painter.setPen(Qt.NoPen)
            painter.setBrush(accent)
            painter.drawRoundedRect(
                QRect(rect.left() + 1, rect.top() + 12, 3,
                      rect.height() - 24), 1.5, 1.5)

        icon_lift = int(round(1.5 * glow)) if selected else 0
        icon_rect = QRect(rect.left() + 12,
                          rect.top() + (rect.height() - 44) // 2 - icon_lift,
                          44, 44)
        icon = index.data(Qt.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull():
            icon.paint(painter, icon_rect)
        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#1f2a36"))
            painter.drawRoundedRect(icon_rect, 9, 9)
            letter = (index.data(Qt.DisplayRole) or "?")[:1].upper()
            fallback = QFont(option.font)
            fallback.setPixelSize(18)
            fallback.setBold(True)
            painter.setFont(fallback)
            painter.setPen(QColor("#7c8fa3"))
            painter.drawText(icon_rect, Qt.AlignCenter, letter)

        badge = index.data(Qt.UserRole + 2) or ""
        badge_text = {"placeholder": "PLACEHOLDER", "obs": "OBS"}.get(badge, "")
        badge_width = 70 if badge == "placeholder" else 38
        right_reserve = badge_width + 22 if badge_text else 12
        text_left = icon_rect.right() + 14
        text_width = rect.width() - (text_left - rect.left()) - right_reserve

        name = str(index.data(Qt.DisplayRole) or "")
        name_font = QFont(option.font)
        name_font.setPixelSize(14)
        name_font.setWeight(QFont.DemiBold)
        painter.setFont(name_font)
        painter.setPen(QColor("#f1f5f9"))
        name_rect = QRect(text_left, rect.top() + 10, text_width, 22)
        painter.drawText(
            name_rect, Qt.AlignLeft | Qt.AlignVCenter,
            QFontMetrics(name_font).elidedText(name, Qt.ElideRight,
                                               name_rect.width()))

        command = str(index.data(Qt.UserRole + 1) or "")
        action = str(index.data(Qt.UserRole + 3) or "")
        if action:
            command_font = QFont(option.font)
            command_font.setPixelSize(11)
            command_color = QColor("#6fbfb5")
        else:
            command_font = monospace_font(11)
            command_color = QColor("#8296aa")
        painter.setFont(command_font)
        painter.setPen(command_color)
        command_rect = QRect(text_left, rect.top() + 34, text_width, 18)
        painter.drawText(
            command_rect, Qt.AlignLeft | Qt.AlignVCenter,
            QFontMetrics(command_font).elidedText(
                command, Qt.ElideRight, command_rect.width()))

        if badge_text:
            badge_rect = QRect(rect.right() - badge_width - 12,
                               rect.top() + 21, badge_width, 22)
            if badge == "obs":
                painter.setPen(QPen(QColor("#2f6f68"), 1))
                painter.setBrush(QColor("#10211f"))
                badge_color = QColor("#7de3d8")
            else:
                painter.setPen(QPen(QColor("#6b4a20"), 1))
                painter.setBrush(QColor("#241a0e"))
                badge_color = QColor("#f6ad55")
            painter.drawRoundedRect(badge_rect, 7, 7)
            badge_font = QFont(option.font)
            badge_font.setPixelSize(9)
            badge_font.setBold(True)
            painter.setFont(badge_font)
            painter.setPen(badge_color)
            painter.drawText(badge_rect, Qt.AlignCenter, badge_text)

        painter.restore()


class AnimatedDialog(QDialog):
    """Dialog that fades in and lifts slightly on first show."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._entrance_started = False
        self._entrance_group = None

    def showEvent(self, event):
        super().showEvent(event)
        if self._entrance_started:
            return
        self._entrance_started = True
        QTimer.singleShot(0, self._play_entrance)

    def _play_entrance(self):
        if not self.isVisible() or reduced_motion():
            return
        final = self.pos()
        start = QPoint(final.x(), final.y() + 10)
        self.setWindowOpacity(0.0)
        self.move(start)
        opacity = QPropertyAnimation(self, b"windowOpacity", self)
        opacity.setDuration(MOTION_ENTER)
        opacity.setStartValue(0.0)
        opacity.setEndValue(1.0)
        opacity.setEasingCurve(enter_curve())
        slide = QPropertyAnimation(self, b"pos", self)
        slide.setDuration(MOTION_ENTER)
        slide.setStartValue(start)
        slide.setEndValue(final)
        slide.setEasingCurve(enter_curve())
        opacity.start()
        slide.start()
        self._entrance_group = (opacity, slide)

        def finish():
            try:
                self.setWindowOpacity(1.0)
                self.move(final)
            except RuntimeError:
                pass
            self._entrance_group = None

        slide.finished.connect(finish)


class AppDialog(AnimatedDialog):
    def __init__(self, parent=None, app=None):
        super().__init__(parent)
        self.action = str(app.get("action") or "") if app else ""
        self._old_label = obs_client.action_label(self.action) if self.action else ""
        if self.action:
            self.setWindowTitle("Edit OBS action")
        else:
            self.setWindowTitle("Edit app" if app else "Add custom app")
        self.setMinimumWidth(560)
        self.icon_file = ""

        if self.action:
            title_text = "Edit OBS action"
        else:
            title_text = "Edit app" if app else "Add a custom app"
        title = QLabel(title_text)
        title.setObjectName("DialogTitle")
        if self.action:
            text_text = ("This entry sends a request to OBS through the "
                         "obs-websocket server instead of a shell command.")
        else:
            text_text = ("The command runs through the shell when you press the "
                         "middle button. Field codes are not expanded.")
        text = QLabel(text_text)
        text.setObjectName("DialogText")
        text.setWordWrap(True)

        self.name = QLineEdit(app["name"] if app else "")
        self.name.setPlaceholderText("e.g. Firefox")
        self.command = QLineEdit(app.get("command", "") if app else "")
        self.command.setPlaceholderText("e.g. firefox")
        self.command.setToolTip(app.get("command", "") if app else "")
        self.icon = QLineEdit(app.get("icon", "") if app else "")
        self.icon.setReadOnly(True)
        self.icon.setPlaceholderText("Resolved automatically from the icon theme")
        self.name.setCursorPosition(0)
        self.command.setCursorPosition(0)
        self.name.setFocus()

        self.action_combo = None
        self.action_hint = None
        if self.action:
            self.action_combo = QComboBox()
            for action in obs_client.ACTION_ORDER:
                self.action_combo.addItem(
                    f"{obs_client.action_label(action)} — "
                    f"{obs_client.action_description(action)}", action)
            index = self.action_combo.findData(self.action)
            if index >= 0:
                self.action_combo.setCurrentIndex(index)
            self.action_hint = QLabel()
            self.action_hint.setObjectName("DialogText")
            self.action_hint.setWordWrap(True)
            self.action_combo.currentIndexChanged.connect(self._sync_action)
            self._sync_action()

        browse = QPushButton("Browse...")
        browse.clicked.connect(self.browse)
        icon_row = QHBoxLayout()
        icon_row.setSpacing(8)
        icon_row.addWidget(self.icon, 1)
        icon_row.addWidget(browse)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton(
            "Save action" if self.action_combo is not None else "Save app")
        save.setObjectName("Primary")
        save.clicked.connect(self.accept)
        install_press_feedback(save)
        buttons.addWidget(cancel)
        buttons.addWidget(save)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(8)
        layout.addWidget(title)
        layout.addWidget(text)
        layout.addSpacing(10)
        layout.addWidget(section_label("Name"))
        layout.addWidget(self.name)
        layout.addSpacing(4)
        if self.action_combo is not None:
            layout.addWidget(section_label("OBS action"))
            layout.addWidget(self.action_combo)
            layout.addWidget(self.action_hint)
        else:
            layout.addWidget(section_label("Command"))
            layout.addWidget(self.command)
        layout.addSpacing(4)
        layout.addWidget(section_label("Icon (optional)"))
        layout.addLayout(icon_row)
        layout.addSpacing(14)
        layout.addLayout(buttons)
        self.resize(600, 390 if self.action_combo is not None else 350)

    def _sync_action(self):
        if self.action_combo is None or self.action_hint is None:
            return
        action = self.action_combo.currentData()
        self.action_hint.setText(obs_client.action_description(action))
        if self.name.text().strip() in ("", self._old_label):
            self.name.setText(obs_client.action_label(action))
            self.name.setCursorPosition(0)

    def browse(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose icon", "", "Images (*.png *.jpg *.jpeg *.svg)")
        if path:
            self.icon_file = path
            self.icon.setText(path)

    def accept(self):
        if not self.name.text().strip():
            QMessageBox.warning(self, "Missing data", "Name is required.")
            return
        if self.action_combo is None and not self.command.text().strip():
            QMessageBox.warning(self, "Missing data", "Command is required.")
            return
        super().accept()

    def values(self):
        action = ""
        if self.action_combo is not None:
            action = str(self.action_combo.currentData() or "")
        command = "" if action else self.command.text().strip()
        return (self.name.text().strip(), command, self.icon_file, action)


class ObsSettingsDialog(AnimatedDialog):
    def __init__(self, parent=None, settings=None):
        super().__init__(parent)
        self.setWindowTitle("OBS integration")
        self.setMinimumWidth(560)
        settings = obs_client.normalize_settings(settings)

        title = QLabel("OBS integration")
        title.setObjectName("DialogTitle")
        text = QLabel(
            "deckd talks to OBS through its WebSocket server. In OBS open "
            "Tools → WebSocket Server Settings, enable the server, then use "
            "the same port and password here.")
        text.setObjectName("DialogText")
        text.setWordWrap(True)

        self.host = QLineEdit(settings["host"])
        self.host.setPlaceholderText("127.0.0.1")
        self.port = QLineEdit(str(settings["port"]))
        self.port.setPlaceholderText("4455")
        self.password = QLineEdit(settings["password"])
        self.password.setEchoMode(QLineEdit.Password)
        self.password.setPlaceholderText("WebSocket password (leave empty if off)")

        host_row = QHBoxLayout()
        host_row.setSpacing(10)
        host_col = QVBoxLayout()
        host_col.setSpacing(4)
        host_col.addWidget(section_label("Host"))
        host_col.addWidget(self.host)
        port_col = QVBoxLayout()
        port_col.setSpacing(4)
        port_col.addWidget(section_label("Port"))
        port_col.addWidget(self.port)
        host_row.addLayout(host_col, 1)
        host_row.addLayout(port_col)

        show_password = QCheckBox("Show password")
        show_password.toggled.connect(
            lambda checked: self.password.setEchoMode(
                QLineEdit.Normal if checked else QLineEdit.Password))

        test_button = QPushButton("Test connection")
        test_button.clicked.connect(self.test_connection)
        install_press_feedback(test_button)
        self.test_result = QLabel("Not tested yet")
        self.test_result.setObjectName("ObsTest")
        self.test_result.setWordWrap(True)
        test_row = QHBoxLayout()
        test_row.setSpacing(10)
        test_row.addWidget(test_button)
        test_row.addWidget(self.test_result, 1)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        save = QPushButton("Save settings")
        save.setObjectName("Primary")
        save.clicked.connect(self.accept)
        install_press_feedback(save)
        buttons.addWidget(cancel)
        buttons.addWidget(save)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(10)
        layout.addWidget(title)
        layout.addWidget(text)
        layout.addSpacing(6)
        layout.addLayout(host_row)
        layout.addWidget(section_label("Password"))
        layout.addWidget(self.password)
        layout.addWidget(show_password)
        layout.addSpacing(4)
        layout.addLayout(test_row)
        layout.addSpacing(6)
        layout.addLayout(buttons)
        self.resize(600, 430)

    def values(self):
        return obs_client.normalize_settings({
            "host": self.host.text().strip(),
            "port": self.port.text().strip(),
            "password": self.password.text(),
        })

    def _set_result(self, text, state=""):
        self.test_result.setText(text)
        self.test_result.setProperty("state", state)
        repolish(self.test_result)

    def test_connection(self):
        settings = self.values()
        self._set_result("Connecting…")
        QApplication.setOverrideCursor(Qt.WaitCursor)
        QApplication.processEvents()
        try:
            client = obs_client.ObsClient(
                host=settings["host"], port=settings["port"],
                password=settings["password"], timeout=0.9)
            client.connect()
            try:
                version = client.request("GetVersion")
            finally:
                client.close()
            obs_version = version.get("obsVersion") or "OBS"
            ws_version = version.get("obsWebSocketVersion") or "?"
            self._set_result(
                f"Connected · OBS {obs_version} · WebSocket {ws_version}", "ok")
        except obs_client.ObsError as exc:
            self._set_result(f"Not connected · {exc}", "error")
        finally:
            QApplication.restoreOverrideCursor()


class ObsActionDialog(AnimatedDialog):
    def __init__(self, parent=None, existing=()):
        super().__init__(parent)
        self.setWindowTitle("Add OBS actions")
        self.setMinimumWidth(600)
        existing = set(existing)
        self.checks = []

        title = QLabel("OBS actions")
        title.setObjectName("DialogTitle")
        text = QLabel(
            "Pick one or more actions. They become normal deck pages with "
            "live OBS status, and can be reordered like any other app.")
        text.setObjectName("DialogText")
        text.setWordWrap(True)

        scroll = QScrollArea()
        scroll.setObjectName("ObsActionScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        container = QWidget()
        container.setObjectName("ObsActionList")
        box = QVBoxLayout(container)
        box.setContentsMargins(4, 4, 4, 4)
        box.setSpacing(3)
        for action in obs_client.ACTION_ORDER:
            icon = QIcon()
            for name in obs_client.action_icons(action):
                icon = resolve_icon(name)
                if not icon.isNull():
                    break
            label = obs_client.action_label(action)
            description = obs_client.action_description(action)
            check = QCheckBox(f"{label}  —  {description}")
            check.setObjectName("ObsActionCheck")
            check.setIcon(icon)
            check.setIconSize(QSize(24, 24))
            check.setToolTip(
                f"{obs_client.action_category(action)} · {action}")
            if action in existing:
                check.setEnabled(False)
                check.setText(f"{label}  —  already on deck")
            self.checks.append((action, check))
            box.addWidget(check)
        box.addStretch(1)
        scroll.setWidget(container)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        add = QPushButton("Add checked")
        add.setObjectName("Primary")
        add.clicked.connect(self.accept)
        install_press_feedback(add)
        buttons.addWidget(cancel)
        buttons.addWidget(add)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(8)
        layout.addWidget(title)
        layout.addWidget(text)
        layout.addSpacing(8)
        layout.addWidget(scroll, 1)
        layout.addSpacing(10)
        layout.addLayout(buttons)
        self.resize(660, 650)

    def selected_actions(self):
        return [action for action, check in self.checks
                if check.isEnabled() and check.isChecked()]

    def accept(self):
        if not self.selected_actions():
            QMessageBox.warning(self, "No action selected",
                                "Check at least one OBS action first.")
            return
        super().accept()


class InstalledDialog(AnimatedDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Add from installed apps")
        self.setMinimumWidth(580)

        title = QLabel("Installed applications")
        title.setObjectName("DialogTitle")
        if IS_WINDOWS:
            hint_text = ("Pick an app from the Start Menu. Its icon is saved "
                         "into icons/ for the deck.")
        else:
            hint_text = ("Pick an app from the system menus. Its .desktop icon "
                         "name is kept for theme refreshes.")
        text = QLabel(hint_text)
        text.setObjectName("DialogText")
        text.setWordWrap(True)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search installed apps...")
        self.search.setClearButtonEnabled(True)
        search_icon = QIcon.fromTheme("edit-find")
        if not search_icon.isNull():
            self.search.addAction(search_icon, QLineEdit.LeadingPosition)

        self.list = QListWidget()
        self.list.setIconSize(QSize(32, 32))
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setUniformItemSizes(True)
        for entry in installed_apps():
            item = QListWidgetItem(resolve_icon(entry["icon"]), entry["name"])
            item.setData(Qt.UserRole, entry)
            item.setSizeHint(QSize(0, 48))
            self.list.addItem(item)
        self.search.textChanged.connect(self.filter)
        self.list.itemDoubleClicked.connect(lambda _item: self.accept())

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        add = QPushButton("Add selected")
        add.setObjectName("Primary")
        add.clicked.connect(self.accept)
        install_press_feedback(add)
        buttons.addWidget(cancel)
        buttons.addWidget(add)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 22, 24, 20)
        layout.setSpacing(8)
        layout.addWidget(title)
        layout.addWidget(text)
        layout.addSpacing(8)
        layout.addWidget(self.search)
        layout.addWidget(self.list, 1)
        layout.addSpacing(10)
        layout.addLayout(buttons)
        self.resize(620, 640)
        if self.list.count():
            self.list.setCurrentRow(0)

    def filter(self, text):
        needle = text.lower()
        first = None
        for row in range(self.list.count()):
            item = self.list.item(row)
            item.setHidden(needle not in item.text().lower())
            if first is None and not item.isHidden():
                first = row
        if first is not None:
            self.list.setCurrentRow(first)
        else:
            self.list.setCurrentRow(-1)

    def selected_entry(self):
        item = self.list.currentItem()
        if item is None or item.isHidden():
            return None
        return item.data(Qt.UserRole)


class OledPreview(QWidget):
    """The 128x64 panel, pixel for pixel, three times size."""

    SCALE = 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(deck_oled.WIDTH * self.SCALE + 16,
                          deck_oled.HEIGHT * self.SCALE + 16)
        self.setAccessibleName("OLED preview")
        self.frame = bytes(1024)
        self.caption = ""

    def show_frame(self, frame, caption=""):
        if (frame, caption) != (self.frame, self.caption):
            self.frame, self.caption = frame, caption
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor("#263240"), 1))
        painter.setBrush(QColor("#000000"))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(.5, .5, -.5, -.5), 8, 8)
        if self.caption:
            painter.setPen(QColor("#7c8fa3"))
            painter.drawText(self.rect().adjusted(16, 16, -16, -16),
                             Qt.AlignCenter | Qt.TextWordWrap, self.caption)
            return
        # SSD1306 page order -> one byte per pixel
        pixels = bytearray(deck_oled.WIDTH * deck_oled.HEIGHT)
        for index, bits in enumerate(self.frame):
            page, x = divmod(index, deck_oled.WIDTH)
            for bit in range(8):
                if bits >> bit & 1:
                    pixels[(page * 8 + bit) * deck_oled.WIDTH + x] = 255
        data = bytes(pixels)
        image = QImage(data, deck_oled.WIDTH, deck_oled.HEIGHT, deck_oled.WIDTH,
                       QImage.Format_Grayscale8)
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.drawImage(QRect(8, 8, deck_oled.WIDTH * self.SCALE,
                                deck_oled.HEIGHT * self.SCALE), image)


class OledCard(QWidget):
    """What the small screen shows: OBS stats, or an image or GIF."""

    changed = pyqtSignal()
    converted = pyqtSignal(str, str)      # cache name, error text

    def __init__(self, settings, obs_status, parent=None):
        super().__init__(parent)
        self.settings = dict(settings)
        self.obs_status = obs_status
        self.media = None
        self.media_name = ""
        self.converting = False
        self.started = 0.0
        self.error = ""
        self.atlas = None
        self.setAcceptDrops(True)
        # One-shot, re-armed by each frame, and only while the card is visible.
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.tick)
        self.converted.connect(self._converted)
        self._build()
        self._sync_controls()

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)     # the window can be 640 px tall

        modes = QHBoxLayout()
        modes.setSpacing(6)
        self.mode_buttons = {}
        for mode, text in (("obs", "OBS stats"), ("media", "Image or GIF")):
            button = QPushButton(text)
            button.setObjectName("Segment")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.clicked.connect(lambda _=False, m=mode: self.set_value("mode", m))
            modes.addWidget(button)
            self.mode_buttons[mode] = button
        modes.addStretch(1)
        self.info = QLabel()
        self.info.setObjectName("EmptyText")
        modes.addWidget(self.info)
        layout.addLayout(modes)

        self.preview = OledPreview()
        self.preview.setToolTip(
            "Hold the middle button on the deck to switch screens")
        layout.addWidget(self.preview, 0, Qt.AlignHCenter)

        file_row = QHBoxLayout()
        file_row.setSpacing(8)
        self.file_label = ElidedLabel("")
        file_row.addWidget(self.file_label, 1)
        choose = QPushButton("Choose file\u2026")
        choose.clicked.connect(self.choose_file)
        self.clear_button = QPushButton("Clear")
        self.clear_button.clicked.connect(lambda: self.set_value("file", ""))
        file_row.addWidget(choose)
        file_row.addWidget(self.clear_button)
        layout.addLayout(file_row)

        options = QHBoxLayout()
        options.setSpacing(8)
        self.combos = {}
        for key, title, choices in (
                ("fit", "Fit", (("cover", "Fill the screen"),
                                ("contain", "Whole picture"))),
                ("dither", "Dither", (("auto", "Automatic"), ("bayer", "Pattern"),
                                      ("floyd", "Diffusion")))):
            options.addWidget(QLabel(title))
            combo = QComboBox()
            for value, label in choices:
                combo.addItem(label, value)
            combo.setAccessibleName(title)
            combo.activated.connect(
                lambda _, k=key, c=combo: self.set_value(k, c.currentData()))
            options.addWidget(combo)
            self.combos[key] = combo
            options.addSpacing(8)
        self.invert_check = QCheckBox("Invert")
        self.invert_check.clicked.connect(
            lambda on: self.set_value("invert", bool(on)))
        options.addWidget(self.invert_check)
        options.addStretch(1)
        layout.addLayout(options)
        layout.addStretch(1)

    # -- settings ----------------------------------------------------------
    def load(self, settings):
        """Take over settings read from disk (no change signal)."""
        self.settings = dict(settings)
        self.error = ""
        self._sync_controls()
        self.tick()

    def set_value(self, key, value):
        if self.settings.get(key) == value:
            return
        self.settings[key] = value
        self.error = ""
        self._sync_controls()
        self.changed.emit()
        self.tick()

    def set_file(self, path):
        base = os.path.abspath(BASE_DIR) + os.sep
        path = os.path.abspath(path)
        if path.startswith(base):
            path = path[len(base):]
        self.settings["mode"] = "media"
        if self.settings.get("file") == path:
            self._sync_controls()
            return
        self.set_value("file", path)

    def choose_file(self):
        start = os.path.dirname(deck_assets.resolve_path(
            self.settings["file"], BASE_DIR)) if self.settings["file"] else ""
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose an image or GIF", start or os.path.expanduser("~"),
            "Images (*.gif *.png *.jpg *.jpeg *.webp)")
        if path:
            self.set_file(path)

    @staticmethod
    def _dropped_path(event):
        for url in event.mimeData().urls():
            path = url.toLocalFile()
            if path.lower().endswith(MEDIA_EXTENSIONS):
                return path
        return ""

    def dragEnterEvent(self, event):
        if self._dropped_path(event):
            event.acceptProposedAction()

    def dropEvent(self, event):
        path = self._dropped_path(event)
        if path:
            event.acceptProposedAction()
            self.set_file(path)

    def _sync_controls(self):
        media = self.settings["mode"] == "media"
        self.mode_buttons[self.settings["mode"]].setChecked(True)
        for key, combo in self.combos.items():
            combo.setCurrentIndex(combo.findData(self.settings[key]))
            combo.setEnabled(media)
        self.invert_check.setChecked(self.settings["invert"])
        self.invert_check.setEnabled(media)
        path = self.settings["file"]
        self.file_label.setText(os.path.basename(path) if path
                                else "No file chosen. You can also drop one here.")
        self.file_label.setToolTip(path)
        self.clear_button.setEnabled(bool(path))

    # -- preview -----------------------------------------------------------
    def showEvent(self, event):
        super().showEvent(event)
        self.tick()

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    def tick(self):
        self.timer.stop()
        if not self.isVisible():
            return
        if Image is None:
            self.preview.show_frame(bytes(1024), "The preview needs Pillow.")
        elif self.settings["mode"] == "media":
            self._tick_media()
        else:
            self._tick_obs()

    def _tick_obs(self):
        if self.atlas is None:
            path = os.path.join(CACHE_DIR, deck_assets.FONT_FILE)
            try:
                if not os.path.isfile(path):
                    os.makedirs(CACHE_DIR, exist_ok=True)
                    deck_assets.build_atlas(path)
            except Exception:
                pass
            self.atlas = deck_oled.Atlas.load(path)
            if self.atlas is None:
                self.preview.show_frame(bytes(1024), "Preview not available.")
                return
        status = self.obs_status()
        live = status.get("connected") and (
            (status.get("recording") and not status.get("paused"))
            or status.get("streaming"))
        blink = not live or int(time.monotonic() * 2) % 2 == 0
        self.preview.show_frame(deck_oled.dashboard(self.atlas, status, blink))
        self.info.setText("Live from OBS" if status.get("connected")
                          else "Not connected")
        self.timer.start(500 if live else 1000)

    def _tick_media(self):
        name = deck_assets.media_key(self.settings, BASE_DIR)
        if not name:
            missing = "File not found" if self.settings["file"] else "No file chosen"
            self.preview.show_frame(bytes(1024), missing)
            self.info.setText("GIF, PNG, JPG or WebP")
            return
        if name != self.media_name:
            self._load(name)
            if name != self.media_name:
                return
        index, wait = self.media.at(time.monotonic() - self.started)
        self.preview.show_frame(self.media.frame(index))
        if self.media.count > 1:
            self.info.setText(f"{self.media.count} frames, "
                              f"{self.media.length:.1f} s loop")
            self.timer.start(max(1, int(wait * 1000) + 1))
        else:
            self.info.setText("Still image")

    def _load(self, name):
        """Open the converted file, or convert it off the UI thread."""
        path = os.path.join(CACHE_DIR, name)
        try:
            media = deck_oled.Media(path)
        except (OSError, ValueError):
            if self.error:
                self.preview.show_frame(bytes(1024), self.error)
                self.info.setText("")
            elif not self.converting:
                self.converting = True
                self.preview.show_frame(bytes(1024), "Converting\u2026")
                source = deck_assets.resolve_path(self.settings["file"], BASE_DIR)
                threading.Thread(target=self._convert, daemon=True,
                                 args=(name, source, path, dict(self.settings))).start()
            return
        if self.media:
            self.media.close()
        self.media, self.media_name = media, name
        self.started = time.monotonic()

    def _convert(self, name, source, path, settings):
        error = ""
        try:
            os.makedirs(CACHE_DIR, exist_ok=True)
            deck_assets.convert_media(source, path, settings)
        except Exception as exc:      # Pillow's text is a path and a class name
            print(f"deckd: preview {source}: {exc}", file=sys.stderr)
            error = "This file is not an image deckd can read."
        try:
            self.converted.emit(name, error)
        except RuntimeError:          # the window closed meanwhile
            pass

    def _converted(self, name, error):
        self.converting = False
        # An error for settings that are no longer selected does not matter.
        if error and name == deck_assets.media_key(self.settings, BASE_DIR):
            self.error = error
        self.tick()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("deckd - app manager")
        self.setMinimumSize(1000, 640)
        self.resize(1120, 720)
        self.setWindowIcon(QIcon(os.path.join(ICONS_DIR, "deckd.png")))
        self.config_error = config_problem()
        self.port, self.baud, self.apps, self.obs = read_config()
        self.oled = read_oled()
        self.obs_worker = obs_client.ObsWorker(self.obs)
        self.dirty = False
        self._entrance_played = False
        self._closing = False
        self._toasts = []
        self._detail_key = None
        self._detail_anim = None
        self._detail_effect = None
        self._build_ui()
        self._build_service_bar()
        self._build_shortcuts()
        self.obs_timer = QTimer(self)
        self.obs_timer.timeout.connect(self.update_obs_state)
        self.obs_timer.start(1000)
        self.refresh()
        self.update_dirty_ui()
        self.update_obs_state()
        self._show_config_state()
        self.set_status(
            f"{len(self.apps)} apps · {self.port} @ {self.baud} baud")

    def _build_ui(self):
        central = QWidget()
        central.setObjectName("Root")
        central.setAttribute(Qt.WA_StyledBackground, True)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._build_header())

        self.banner = QLabel()
        self.banner.setObjectName("Banner")
        self.banner.setWordWrap(True)
        self.banner.hide()
        root.addWidget(self.banner)

        body = self.body = QWidget()
        body_layout = QHBoxLayout(body)
        body_layout.setContentsMargins(18, 18, 18, 12)
        body_layout.setSpacing(16)
        body_layout.addWidget(self._build_apps_panel())
        body_layout.addWidget(self._build_details_panel(), 1)
        root.addWidget(body, 1)
        self.setCentralWidget(central)

    def _build_header(self):
        header = QFrame()
        header.setObjectName("Header")
        header.setFixedHeight(78)
        layout = QHBoxLayout(header)
        layout.setContentsMargins(20, 12, 20, 12)
        layout.setSpacing(12)

        logo = QLabel()
        logo.setFixedSize(42, 42)
        pixmap = QPixmap(os.path.join(ICONS_DIR, "deckd.png"))
        if not pixmap.isNull():
            logo.setPixmap(pixmap.scaled(42, 42, Qt.KeepAspectRatio,
                                         Qt.SmoothTransformation))
        layout.addWidget(logo)

        titles = QVBoxLayout()
        titles.setSpacing(0)
        brand = QLabel("deckd")
        brand.setObjectName("Brand")
        subtitle = QLabel("Stream Deck app manager")
        subtitle.setObjectName("Subtitle")
        titles.addWidget(brand)
        titles.addWidget(subtitle)
        layout.addLayout(titles)
        layout.addStretch(1)

        self.obs_chip = ObsChip("OBS · offline")
        self.obs_chip.setObjectName("ObsChip")
        self.obs_chip.setProperty("state", "offline")
        self.obs_chip.setToolTip("Connect deckd to OBS WebSocket")
        self.obs_chip.clicked.connect(self.open_obs_settings)
        layout.addWidget(self.obs_chip)

        self.port_chip = QLabel(f"{self.port} · {self.baud} baud")
        self.port_chip.setObjectName("Chip")
        self.port_chip.setToolTip(f"Config: {CONFIG_PATH}")
        layout.addWidget(self.port_chip)

        refresh = self.refresh_button = QPushButton("Refresh icons")
        refresh.setToolTip("Re-resolve every icon from the current theme (Ctrl+R)")
        refresh.clicked.connect(self.refresh_icons)
        install_press_feedback(refresh)
        layout.addWidget(refresh)

        self.save_button = QPushButton("Save changes")
        self.save_button.setObjectName("Primary")
        self.save_button.setToolTip("Write config.yaml (Ctrl+S)")
        self.save_button.clicked.connect(self.save)
        install_press_feedback(self.save_button)
        layout.addWidget(self.save_button)
        return header

    def _build_apps_panel(self):
        panel = QFrame()
        panel.setObjectName("Panel")
        panel.setFixedWidth(380)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(16, 14, 16, 16)
        layout.setSpacing(12)

        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(section_label("Apps"))
        top.addStretch(1)
        self.count_label = QLabel("0")
        self.count_label.setObjectName("CountBadge")
        self._app_count = None
        self._count_anim = None
        top.addWidget(self.count_label)
        layout.addLayout(top)

        self.search = QLineEdit()
        self.search.setObjectName("Search")
        self.search.setPlaceholderText("Filter apps...")
        self.search.setClearButtonEnabled(True)
        search_icon = QIcon.fromTheme("edit-find")
        if not search_icon.isNull():
            self.search.addAction(search_icon, QLineEdit.LeadingPosition)
        self.search.textChanged.connect(self.apply_filter)
        layout.addWidget(self.search)

        self.list = AppList()
        self.list.setObjectName("AppList")
        self.list.setItemDelegate(AppDelegate(self.list))
        self.list.setIconSize(QSize(44, 44))
        self.list.setMouseTracking(True)
        self.list.setSpacing(3)
        self.list.setUniformItemSizes(True)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.list.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.list.currentRowChanged.connect(self.update_details)
        self.list.itemClicked.connect(lambda _: self.show_section(0))
        layout.addWidget(self.list, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        add = QPushButton("+ Add app")
        add.setObjectName("Primary")
        add.setToolTip("Create a custom entry (Ctrl+N)")
        add.clicked.connect(self.add_custom)
        install_press_feedback(add)
        installed = QPushButton("From installed")
        installed.setToolTip("Pick an app from the system menus (Ctrl+I)")
        installed.clicked.connect(self.add_from_installed)
        install_press_feedback(installed)
        obs = QPushButton("+ OBS")
        obs.setToolTip("Add an integrated OBS action")
        obs.clicked.connect(self.add_obs_actions)
        install_press_feedback(obs)
        actions.addWidget(add)
        actions.addWidget(installed)
        actions.addWidget(obs)
        actions.addStretch(1)
        layout.addLayout(actions)
        return panel

    def _build_details_panel(self):
        panel = QFrame()
        panel.setObjectName("Panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(22, 20, 22, 18)
        layout.setSpacing(0)

        self.stack = QStackedWidget()
        self.empty_page = self._build_empty_page()
        self.details_page = self._build_details_page()
        self.stack.addWidget(self.empty_page)
        self.stack.addWidget(self.details_page)

        self.oled_card = OledCard(self.oled, lambda: self.obs_worker.status())
        self.oled_card.changed.connect(self._oled_changed)

        switch = QHBoxLayout()
        switch.setSpacing(6)
        self.sections = QStackedWidget()
        self.section_buttons = []
        for index, (text, widget) in enumerate(
                (("Page", self.stack), ("OLED screen", self.oled_card))):
            button = QPushButton(text)
            button.setObjectName("Tab")
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setChecked(index == 0)
            button.clicked.connect(lambda _=False, i=index: self.show_section(i))
            switch.addWidget(button)
            self.section_buttons.append(button)
            self.sections.addWidget(widget)
        switch.addStretch(1)
        layout.addLayout(switch)
        layout.addSpacing(14)
        layout.addWidget(self.sections, 1)
        return panel

    def show_section(self, index):
        self.section_buttons[index].setChecked(True)
        self.sections.setCurrentIndex(index)

    def _oled_changed(self):
        self.oled = dict(self.oled_card.settings)
        self.mark_dirty()

    def _build_empty_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(24, 34, 24, 34)
        layout.setSpacing(10)
        layout.addStretch(1)

        icon = QLabel()
        pixmap = QPixmap(os.path.join(ICONS_DIR, "deckd.png"))
        if not pixmap.isNull():
            icon.setPixmap(pixmap.scaled(72, 72, Qt.KeepAspectRatio,
                                         Qt.SmoothTransformation))
        icon.setAlignment(Qt.AlignCenter)
        layout.addWidget(icon, 0, Qt.AlignHCenter)

        self.empty_title = QLabel("No app selected")
        self.empty_title.setObjectName("EmptyTitle")
        self.empty_title.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.empty_title)

        self.empty_text = QLabel(
            "Select a page on the left to preview its icon and settings.")
        self.empty_text.setObjectName("EmptyText")
        self.empty_text.setAlignment(Qt.AlignCenter)
        self.empty_text.setWordWrap(True)
        layout.addWidget(self.empty_text)
        layout.addStretch(1)
        return page

    def _build_details_page(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        top = QHBoxLayout()
        top.setSpacing(16)
        self.preview = QLabel()
        self.preview.setObjectName("IconTile")
        self.preview.setFixedSize(104, 104)
        self.preview.setAlignment(Qt.AlignCenter)
        top.addWidget(self.preview)

        title_col = QVBoxLayout()
        title_col.setSpacing(4)
        self.name_label = QLabel()
        self.name_label.setObjectName("AppName")
        self.name_label.setWordWrap(True)
        title_col.addWidget(self.name_label)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)
        self.position_label = QLabel()
        self.position_label.setObjectName("AppPosition")
        meta_row.addWidget(self.position_label)
        self.placeholder_badge = QLabel("PLACEHOLDER")
        self.placeholder_badge.setObjectName("WarningBadge")
        self.placeholder_badge.setToolTip(
            "No theme icon matched; this entry uses a generated icon.")
        meta_row.addWidget(self.placeholder_badge)
        self.action_badge = QLabel("OBS")
        self.action_badge.setObjectName("ObsBadge")
        self.action_badge.setToolTip(
            "This deck page runs an integrated OBS action.")
        meta_row.addWidget(self.action_badge)
        meta_row.addStretch(1)
        title_col.addLayout(meta_row)
        title_col.addStretch(1)
        top.addLayout(title_col, 1)
        layout.addLayout(top)

        self.placeholder_banner = QFrame()
        self.placeholder_banner.setObjectName("Warning")
        banner_layout = QHBoxLayout(self.placeholder_banner)
        banner_layout.setContentsMargins(12, 10, 12, 10)
        warning = QLabel(
            "No theme icon matched this app. The generated placeholder is "
            "used on the deck. Install the app/theme, then press Refresh icons.")
        warning.setObjectName("WarningText")
        warning.setWordWrap(True)
        banner_layout.addWidget(warning)
        layout.addWidget(self.placeholder_banner)

        self.obs_card = ObsCard()
        self.obs_card.setObjectName("ObsCard")
        card_layout = QVBoxLayout(self.obs_card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        card_layout.setSpacing(5)
        card_top = QHBoxLayout()
        card_top.setSpacing(10)
        self.obs_action_label = QLabel()
        self.obs_action_label.setObjectName("ObsActionName")
        card_top.addWidget(self.obs_action_label)
        card_top.addStretch(1)
        self.obs_live_label = QLabel()
        self.obs_live_label.setObjectName("ObsLive")
        card_top.addWidget(self.obs_live_label)
        card_layout.addLayout(card_top)
        self.obs_action_text = QLabel()
        self.obs_action_text.setObjectName("ObsActionText")
        self.obs_action_text.setWordWrap(True)
        card_layout.addWidget(self.obs_action_text)
        obs_hint = QLabel(
            "Runs through the OBS WebSocket connection, not the shell. "
            "Use the middle deck button or Run now.")
        obs_hint.setObjectName("ObsActionText")
        obs_hint.setWordWrap(True)
        card_layout.addWidget(obs_hint)
        layout.addWidget(self.obs_card)

        self.command_section = section_label("Command")
        layout.addWidget(self.command_section)
        self.command_label = QLabel()
        self.command_label.setObjectName("CommandBox")
        self.command_label.setFont(monospace_font(12))
        self.command_label.setWordWrap(True)
        self.command_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.command_label.setSizePolicy(QSizePolicy.Preferred,
                                         QSizePolicy.Minimum)
        layout.addWidget(self.command_label)

        meta_grid = QGridLayout()
        meta_grid.setHorizontalSpacing(24)
        meta_grid.setVerticalSpacing(4)
        meta_grid.addWidget(section_label("Theme icon"), 0, 0)
        meta_grid.addWidget(section_label("Icon file"), 0, 1)
        self.theme_value = QLabel()
        self.theme_value.setObjectName("MetaValue")
        self.theme_value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.icon_value = QLabel()
        self.icon_value.setObjectName("MetaValue")
        self.icon_value.setTextInteractionFlags(Qt.TextSelectableByMouse)
        meta_grid.addWidget(self.theme_value, 1, 0)
        meta_grid.addWidget(self.icon_value, 1, 1)
        meta_grid.setColumnStretch(0, 1)
        meta_grid.setColumnStretch(1, 1)
        layout.addLayout(meta_grid)
        layout.addStretch(1)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.edit_button = QPushButton("Edit app")
        self.edit_button.clicked.connect(self.edit_app)
        install_press_feedback(self.edit_button)
        remove = QPushButton("Remove")
        remove.setObjectName("Danger")
        remove.clicked.connect(self.remove_app)
        install_press_feedback(remove)
        self.run_button = QPushButton("Run now")
        self.run_button.setObjectName("Primary")
        self.run_button.setToolTip("Send this OBS action right now")
        self.run_button.clicked.connect(self.run_selected_action)
        install_press_feedback(self.run_button)
        up = QPushButton("↑")
        up.setObjectName("IconButton")
        up.setToolTip("Move selected app up")
        up.clicked.connect(lambda: self.move_app(-1))
        install_press_feedback(up)
        down = QPushButton("↓")
        down.setObjectName("IconButton")
        down.setToolTip("Move selected app down")
        down.clicked.connect(lambda: self.move_app(1))
        install_press_feedback(down)
        actions.addWidget(self.edit_button)
        actions.addWidget(remove)
        actions.addWidget(self.run_button)
        actions.addStretch(1)
        actions.addWidget(up)
        actions.addWidget(down)
        layout.addLayout(actions)
        return page

    def _build_service_bar(self):
        bar = self.statusBar()
        if not isinstance(bar, GlassStatusBar):
            bar = GlassStatusBar(self)
            self.setStatusBar(bar)
        bar.setSizeGripEnabled(False)
        bar.setContentsMargins(22, 8, 22, 18)

        self.glass_dock = GlassSurface(bar, radius=19)
        self.glass_dock.setObjectName("GlassDock")
        self.glass_dock.setMinimumHeight(64)
        self.glass_dock.set_ambient(True, strength=38.0, band=28.0, blur=1.2,
                                    zoom=0.26)
        self.glass_dock.enable_hover_lift()
        dock = QHBoxLayout(self.glass_dock)
        dock.setContentsMargins(18, 6, 14, 6)
        dock.setSpacing(8)

        self.status_message = ElidedLabel("")
        self.status_message.setObjectName("DockMessage")
        self.status_message.setMinimumWidth(140)
        dock.addWidget(self.status_message, 1)

        divider = QFrame()
        divider.setObjectName("DockDivider")
        divider.setFixedWidth(1)
        divider.setFixedHeight(20)
        dock.addWidget(divider)

        self.service_label = QLabel()
        self.service_label.setObjectName("ServiceState")
        self.service_dot = StatusDot()
        self.start_button = QPushButton("Start")
        self.stop_button = QPushButton("Stop")
        self.restart_button = QPushButton("Restart")
        self.login_check = QCheckBox("Start at login")
        if IS_WINDOWS:
            self.start_button.setToolTip("Start deckd in the background")
            self.stop_button.setToolTip("Stop the running deckd process")
            self.restart_button.setToolTip("Restart deckd")
            self.login_check.setToolTip(
                "Start deckd automatically at Windows logon (Startup folder)")
        else:
            self.start_button.setToolTip("systemctl --user start deckd.service")
            self.stop_button.setToolTip("systemctl --user stop deckd.service")
            self.restart_button.setToolTip("systemctl --user restart deckd.service")
            self.login_check.setToolTip(
                "Enable or disable deckd.service for the next login")
        self.start_button.clicked.connect(
            lambda: self.run_service_action("start"))
        self.stop_button.clicked.connect(
            lambda: self.run_service_action("stop"))
        self.restart_button.clicked.connect(
            lambda: self.run_service_action("restart"))
        self.login_check.toggled.connect(self.set_start_at_login)
        install_press_feedback(self.start_button)
        install_press_feedback(self.stop_button)
        install_press_feedback(self.restart_button)

        dock.addWidget(section_label("Service"))
        dock.addWidget(self.service_dot)
        dock.addWidget(self.service_label)
        dock.addWidget(self.start_button)
        dock.addWidget(self.stop_button)
        dock.addWidget(self.restart_button)
        dock.addWidget(self.login_check)

        bar.addPermanentWidget(self.glass_dock, 1)

        self.service_timer = QTimer(self)
        self.service_timer.timeout.connect(self.update_service_state)
        self.service_timer.start(5000)
        self.update_service_state()

    def _build_shortcuts(self):
        self.shortcuts = [
            QShortcut(QKeySequence("Ctrl+S"), self, activated=self.save),
            QShortcut(QKeySequence("Ctrl+N"), self, activated=self.add_custom),
            QShortcut(QKeySequence("Ctrl+I"), self,
                      activated=self.add_from_installed),
            QShortcut(QKeySequence("Ctrl+R"), self,
                      activated=self.refresh_icons)]

    def _show_config_state(self):
        """Nothing can be edited while config.yaml cannot be read."""
        broken = bool(self.config_error)
        if broken:
            self.banner.setText(
                f"{self.config_error} Nothing is changed or saved until it is "
                "fixed; this window then reloads it.")
        self.banner.setVisible(broken)
        self.body.setEnabled(not broken)
        self.refresh_button.setEnabled(not broken)
        self.obs_chip.setEnabled(not broken)
        for shortcut in self.shortcuts:
            shortcut.setEnabled(not broken)
        self.update_dirty_ui()

    def reload_if_fixed(self):
        """Polled with the OBS state, only while the file is broken."""
        problem = config_problem()
        if problem:
            if problem != self.config_error:
                self.config_error = problem
                self._show_config_state()
            return
        self.config_error = ""
        self.port, self.baud, self.apps, self.obs = read_config()
        self.oled = read_oled()
        self.obs_worker.configure(self.obs)
        self.oled_card.load(self.oled)
        self.port_chip.setText(f"{self.port} · {self.baud} baud")
        self.dirty = False
        self.refresh()
        self._show_config_state()
        self.set_status(f"Reloaded config.yaml · {len(self.apps)} apps")

    def update_obs_state(self):
        if self.config_error:
            self.reload_if_fixed()
        status = self.obs_worker.status()
        mode = obs_mode(status)
        text = obs_chip_text(status)
        if self.obs_chip.text() != text:
            self.obs_chip.setText(text)
        self.obs_chip.set_mode(mode)
        self.obs_chip.setToolTip(obs_tooltip(status, self.obs))
        row = self.current_row()
        action = self.apps[row].get("action", "") if row >= 0 else ""
        if action and hasattr(self, "obs_live_label"):
            live = obs_detail_text(status)
            if self.obs_live_label.text() != live:
                self.obs_live_label.setText(live)
            if self.obs_live_label.property("state") != mode:
                self.obs_live_label.setProperty("state", mode)
                repolish(self.obs_live_label)
            self.obs_card.set_mode(mode)

    def open_obs_settings(self):
        dialog = ObsSettingsDialog(self, self.obs)
        if dialog.exec_() != QDialog.Accepted:
            return
        settings = dialog.values()
        if settings == self.obs:
            return
        self.obs = settings
        self.obs_worker.configure(self.obs)
        self.mark_dirty()
        self.update_obs_state()
        message = "OBS settings updated · save to apply"
        self.set_status(message)
        self.show_toast(message, "info", 2600)

    def add_obs_actions(self):
        existing = {app.get("action") for app in self.apps if app.get("action")}
        dialog = ObsActionDialog(self, existing)
        if dialog.exec_() != QDialog.Accepted:
            return
        actions = dialog.selected_actions()
        if not actions:
            return
        self.search.clear()
        for action in actions:
            app = {
                "name": obs_client.action_label(action),
                "command": "",
                "action": action,
                "icon": "",
                "theme_icon": "",
            }
            refresh_icon(app)
            self.apps.append(app)
        self.mark_dirty()
        self.refresh(len(self.apps) - 1)
        self.set_status(
            f"Added {len(actions)} OBS action(s) - save to apply")

    def run_selected_action(self):
        row = self.current_row()
        if row < 0:
            return
        action = self.apps[row].get("action", "")
        if not action:
            return
        if not self.obs_worker.run(action):
            QMessageBox.warning(self, "OBS action",
                                f"Unknown OBS action: {action}")
            return
        label = obs_client.action_label(action)
        if self.obs_worker.status().get("connected"):
            message = f"OBS · {label} sent"
            self.show_toast(message, "success", 2200)
        else:
            message = f"OBS · {label} queued (OBS offline)"
            self.show_toast(message, "info", 2600)
        self.set_status(message)
        self.update_obs_state()

    def set_status(self, message):
        if hasattr(self, "status_message"):
            self.status_message.setText(message)

    def show_toast(self, message, kind="success", duration=3000):
        if not message or not self.isVisible() or self._closing:
            return None
        parent = self.centralWidget()
        if parent is None:
            return None
        for toast in self._toasts:
            if toast.matches(message, kind):
                toast.restart(duration)
                return toast
        max_width = max(280, min(420, parent.width() - 48))
        toast = Toast(parent, message, kind, duration, max_width=max_width)
        toast._on_closed = lambda: self._remove_toast(toast)
        self._toasts.insert(0, toast)
        while len(self._toasts) > 3:
            extra = self._toasts.pop()
            extra.dismiss()
        self._layout_toasts(new_toast=toast, animate=True)
        return toast

    def _grab_toast_backdrop(self, rect):
        """Snapshot app pixels for glass refraction, without toast layers.

        A new toast is laid out where an older toast currently sits, so the
        older ones are hidden for the (synchronous) grab; otherwise their
        pixels would be baked into the new slab and then slide away.
        """
        parent = self.centralWidget()
        if parent is None:
            return QPixmap()
        hidden = []
        for toast in self._toasts:
            if toast.isVisible():
                toast.setVisible(False)
                hidden.append(toast)
        shot = parent.grab(rect)
        for toast in hidden:
            toast.setVisible(True)
        return shot

    def _layout_toasts(self, new_toast=None, animate=True):
        parent = self.centralWidget()
        if parent is None:
            return
        y = 90
        for toast in list(self._toasts):
            if toast._dismissing:
                continue
            x = max(12, (parent.width() - toast.width()) // 2)
            target = QPoint(x, y)
            if toast is new_toast:
                toast.enter(target)
            else:
                toast.move_to(target, animate)
            y += toast.height() + 8

    def _remove_toast(self, toast):
        if toast in self._toasts:
            self._toasts.remove(toast)
            self._layout_toasts(animate=True)

    def _install_dock_shadow(self):
        if not hasattr(self, "glass_dock"):
            return
        if self.glass_dock.graphicsEffect() is not None:
            return
        shadow = QGraphicsDropShadowEffect(self.glass_dock)
        shadow.setBlurRadius(18)
        shadow.setOffset(0, 4)
        shadow.setColor(QColor(0, 0, 0, 120))
        self.glass_dock.setGraphicsEffect(shadow)
        self._dock_shadow = shadow
        self.glass_dock.refresh_hover()

    def showEvent(self, event):
        super().showEvent(event)
        if self._entrance_played:
            return
        self._entrance_played = True
        if reduced_motion():
            self._install_dock_shadow()
            return
        fade_widget_in(self.centralWidget(), MOTION_ENTER)
        fade_widget_in(self.glass_dock, MOTION_ENTER, delay=70,
                       on_finished=self._install_dock_shadow)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if getattr(self, "_toasts", None):
            self._layout_toasts(animate=False)

    def mark_dirty(self):
        self.dirty = True
        self.update_dirty_ui()

    def update_dirty_ui(self):
        if not hasattr(self, "save_button"):
            return
        self.save_button.setEnabled(self.dirty and not self.config_error)
        suffix = " · unsaved" if self.dirty else ""
        self.setWindowTitle(f"deckd - app manager{suffix}")

    def update_service_state(self):
        state = service_status()
        installed = state != "not installed"
        key = state.replace(" ", "-")
        label = {"running": "Running", "stopped": "Stopped",
                 "not installed": "Not installed"}.get(state, state)
        self.service_label.setText(label)
        self.service_label.setProperty("state", key)
        repolish(self.service_label)
        if hasattr(self, "service_dot"):
            self.service_dot.set_state(state)
        self.start_button.setEnabled(installed and state != "running")
        self.stop_button.setEnabled(installed and state == "running")
        self.restart_button.setEnabled(installed)
        self.login_check.setEnabled(installed)
        enabled = service_enabled() if installed else False
        self.login_check.blockSignals(True)
        self.login_check.setChecked(enabled)
        self.login_check.blockSignals(False)

    def run_service_action(self, action):
        if IS_WINDOWS:
            ok, detail = windows_service_action(action)
            if not ok:
                QMessageBox.warning(
                    self, "deckd service",
                    f"Could not {action} deckd.\n{detail}".strip(),
                )
            else:
                done = {"start": "started", "stop": "stopped",
                        "restart": "restarted"}.get(action, action)
                message = f"deckd {done}"
                self.show_toast(message, "success", 2400)
                self.set_status(message)
            self.update_service_state()
            return
        result = run_systemctl(action, SERVICE)
        if result is None or result.returncode != 0:
            detail = ""
            if result is not None:
                detail = (result.stderr or result.stdout).strip()
            QMessageBox.warning(
                self, "deckd service",
                f"systemctl --user {action} failed.\n{detail}".strip(),
            )
        else:
            done = {"start": "started", "stop": "stopped",
                    "restart": "restarted"}.get(action, action)
            message = f"deckd service {done}"
            self.show_toast(message, "success", 2400)
            self.set_status(message)
        self.update_service_state()

    def set_start_at_login(self, checked):
        if IS_WINDOWS:
            ok, detail = windows_set_autostart(checked)
            if not ok:
                QMessageBox.warning(
                    self, "deckd autostart",
                    f"Could not update autostart.\n{detail}".strip(),
                )
            else:
                message = ("Start at login enabled" if checked
                           else "Start at login disabled")
                self.show_toast(message, "info", 2200)
                self.set_status(message)
            self.update_service_state()
            return
        if service_status() == "not installed":
            return
        action = "enable" if checked else "disable"
        result = run_systemctl(action, SERVICE)
        if result is None or result.returncode != 0:
            detail = ""
            if result is not None:
                detail = (result.stderr or result.stdout).strip()
            QMessageBox.warning(
                self, "deckd service",
                f"systemctl --user {action} failed.\n{detail}".strip(),
            )
        else:
            message = ("Start at login enabled" if checked
                       else "Start at login disabled")
            self.show_toast(message, "info", 2200)
            self.set_status(message)
        self.update_service_state()

    def refresh(self, select=None):
        if select is None:
            select = self.list.currentRow()
        self.list.blockSignals(True)
        self.list.clear()
        for app in self.apps:
            icon = page_icon(app)
            action = str(app.get("action") or "")
            item = QListWidgetItem()
            item.setData(Qt.DisplayRole, app["name"])
            item.setData(Qt.DecorationRole, icon)
            if action:
                subtitle = f"OBS · {obs_client.action_description(action)}"
            else:
                subtitle = app["command"]
            item.setData(Qt.UserRole + 1, subtitle)
            stand_in = is_placeholder(app) and not deck_assets.glyph_for(app)
            if stand_in:
                badge = "placeholder"
            elif action:
                badge = "obs"
            else:
                badge = ""
            item.setData(Qt.UserRole + 2, badge)
            item.setData(Qt.UserRole + 3, action)
            item.setSizeHint(QSize(0, AppDelegate.ROW_HEIGHT))
            if stand_in:
                item.setToolTip(
                    "No theme icon found; this entry uses a generated placeholder.")
            elif action:
                item.setToolTip(
                    f"{obs_client.action_label(action)} · "
                    f"{obs_client.action_description(action)}\n{action}")
            self.list.addItem(item)
        self.list.blockSignals(False)

        self._set_app_count(len(self.apps))
        if self.apps:
            row = max(0, min(select, len(self.apps) - 1))
            self.list.setCurrentRow(row)
        else:
            self.list.setCurrentRow(-1)
        self.apply_filter()
        self.update_details()

    def apply_filter(self):
        needle = self.search.text().strip().lower()
        first_visible = -1
        for row, app in enumerate(self.apps):
            item = self.list.item(row)
            if item is None:
                continue
            action = str(app.get("action") or "")
            haystack = " ".join((
                app["name"], app.get("command") or "", action,
                obs_client.action_label(action) if action else "",
                obs_client.action_description(action) if action else "",
            )).lower()
            hidden = bool(needle) and needle not in haystack
            item.setHidden(hidden)
            if not hidden and first_visible < 0:
                first_visible = row

        current = self.list.currentRow()
        if first_visible < 0:
            self.list.setCurrentRow(-1)
        elif current < 0 or self.list.item(current).isHidden():
            self.list.setCurrentRow(first_visible)
        self.update_details()

    def _set_app_count(self, count):
        old = self._app_count
        self._app_count = count
        if old is None or old == count or reduced_motion():
            if self._count_anim is not None:
                self._count_anim.stop()
                self._count_anim.deleteLater()
                self._count_anim = None
            self.count_label.setText(str(count))
            return
        if self._count_anim is not None:
            self._count_anim.stop()
            self._count_anim.deleteLater()
        animation = QVariantAnimation(self)
        animation.setStartValue(old)
        animation.setEndValue(count)
        animation.setDuration(300)
        animation.setEasingCurve(settle_curve())
        animation.valueChanged.connect(
            lambda value: self.count_label.setText(str(int(round(value)))))
        self._count_anim = animation

        def finish():
            self.count_label.setText(str(count))
            if self._count_anim is animation:
                self._count_anim = None
            animation.deleteLater()

        animation.finished.connect(finish)
        animation.start()

    def _clear_detail_effect(self):
        if self._detail_anim is not None:
            self._detail_anim.stop()
            self._detail_anim.deleteLater()
            self._detail_anim = None
        effect = self._detail_effect
        self._detail_effect = None
        if effect is not None:
            try:
                page = effect.parent()
                if page is not None and page.graphicsEffect() is effect:
                    page.setGraphicsEffect(None)
            except RuntimeError:
                pass

    def _animate_detail_page(self, page):
        self._clear_detail_effect()
        if reduced_motion() or not page.isVisible():
            return
        effect = QGraphicsOpacityEffect(page)
        effect.setOpacity(0.0)
        page.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", self)
        animation.setDuration(190)
        animation.setStartValue(0.0)
        animation.setEndValue(1.0)
        animation.setEasingCurve(enter_curve())
        self._detail_effect = effect
        self._detail_anim = animation

        def finish():
            try:
                if page.graphicsEffect() is effect:
                    page.setGraphicsEffect(None)
            except RuntimeError:
                pass
            if self._detail_effect is effect:
                self._detail_effect = None
                self._detail_anim = None
                animation.deleteLater()

        animation.finished.connect(finish)
        animation.start()

    def update_details(self, *_args):
        row = self.current_row()
        target = ("details", row) if row >= 0 else ("empty", -1)
        changed = target != self._detail_key
        self._detail_key = target
        if row < 0:
            if self.apps and self.search.text().strip():
                self.empty_title.setText("No matches")
                self.empty_text.setText(
                    "No app or OBS action matches that filter.")
            else:
                self.empty_title.setText("No app selected")
                self.empty_text.setText(
                    "Select a page on the left to preview its icon and settings.")
            self.stack.setCurrentWidget(self.empty_page)
            if changed:
                self._animate_detail_page(self.empty_page)
            return

        self.stack.setCurrentWidget(self.details_page)
        app = self.apps[row]
        placeholder = is_placeholder(app)
        action = str(app.get("action") or "")
        self.name_label.setText(app["name"])
        self.position_label.setText(f"App {row + 1} of {len(self.apps)}")
        self.placeholder_badge.setVisible(placeholder)
        self.placeholder_banner.setVisible(placeholder)
        self.action_badge.setVisible(bool(action))
        self.obs_card.setVisible(bool(action))
        self.command_section.setVisible(not action)
        self.command_label.setVisible(not action)
        self.run_button.setVisible(bool(action))
        self.edit_button.setText("Edit action" if action else "Edit app")
        if action:
            self.obs_action_label.setText(
                f"OBS · {obs_client.action_label(action)}")
            self.obs_action_text.setText(
                f"{obs_client.action_description(action)}  ·  {action}")
            self.obs_live_label.setText(obs_detail_text(self.obs_worker.status()))
            self.obs_live_label.setProperty(
                "state", obs_mode(self.obs_worker.status()))
            repolish(self.obs_live_label)
            self.obs_card.set_mode(obs_mode(self.obs_worker.status()))
        else:
            self.command_label.setText(app.get("command") or "")
            self.obs_card.set_mode("offline")

        self.preview.setProperty("placeholder",
                                 "true" if placeholder else "false")
        repolish(self.preview)
        icon = page_icon(app)
        if icon.isNull():
            self.preview.clear()
        else:
            self.preview.setPixmap(icon.pixmap(96, 96))

        self.theme_value.setText(
            "deckd glyph" if deck_assets.glyph_for(app)
            else app.get("theme_icon") or "generated placeholder")
        self.icon_value.setText(app.get("icon") or "not set")
        if changed:
            self._animate_detail_page(self.details_page)

    def current_row(self):
        row = self.list.currentRow()
        if 0 <= row < len(self.apps) and not self.list.item(row).isHidden():
            return row
        return -1

    def add_installed_entry(self, entry):
        self.search.clear()
        app = {
            "name": entry["name"],
            "command": entry["command"],
            "action": "",
            "icon": "",
            "theme_icon": entry.get("icon", ""),
        }
        refresh_icon(app)
        self.apps.append(app)
        self.mark_dirty()
        self.refresh(len(self.apps) - 1)
        self.set_status(f"Added {app['name']} - save to apply")

    def add_from_installed(self):
        dialog = InstalledDialog(self)
        if dialog.exec_() == QDialog.Accepted:
            entry = dialog.selected_entry()
            if entry:
                self.add_installed_entry(entry)

    def add_custom(self):
        dialog = AppDialog(self)
        if dialog.exec_() != QDialog.Accepted:
            return
        name, command, icon_file, action = dialog.values()
        self.search.clear()
        app = {"name": name, "command": command, "action": action,
               "icon": "", "theme_icon": ""}
        if icon_file:
            app["icon"] = save_icon(QIcon(icon_file), name)
        if not app["icon"]:
            refresh_icon(app)
        self.apps.append(app)
        self.mark_dirty()
        self.refresh(len(self.apps) - 1)
        self.set_status(f"Added {name} - save to apply")

    def edit_app(self):
        row = self.current_row()
        if row < 0:
            return
        app = self.apps[row]
        dialog = AppDialog(self, app)
        if dialog.exec_() != QDialog.Accepted:
            return
        name, command, icon_file, action = dialog.values()
        theme_icon = app.get("theme_icon", "")
        if command != app.get("command") or action != app.get("action"):
            theme_icon = ""
        new = dict(app, name=name, command=command, action=action,
                   icon=app.get("icon", ""), theme_icon=theme_icon)
        if icon_file:
            new.pop("icon_file", None)   # it would win over the new choice
            rel_path = save_icon(QIcon(icon_file), name)
            if rel_path:
                new["icon"] = rel_path
            new["theme_icon"] = ""
        else:
            refresh_icon(new)
        self.apps[row] = new
        self.mark_dirty()
        self.refresh(row)
        self.set_status(f"Edited {name} - save to apply")

    def refresh_icons(self):
        placeholders = refresh_all_icons(self.apps)
        try:
            write_config(self.port, self.baud, self.apps, self.obs, self.oled)
        except OSError as exc:
            QMessageBox.warning(self, "Refresh icons",
                                f"Could not save config.yaml:\n{exc}")
            return
        self.dirty = False
        self.update_dirty_ui()
        self.refresh()
        message = (f"Icons refreshed · {placeholders} placeholder(s) · "
                   "config saved")
        self.set_status(message)
        self.show_toast(message, "success", 3200)

    def remove_app(self):
        row = self.current_row()
        if row >= 0:
            name = self.apps[row]["name"]
            self.apps.pop(row)
            self.mark_dirty()
            self.refresh(row)
            self.set_status(f"Removed {name} - save to apply")

    def move_app(self, delta):
        row = self.current_row()
        target = row + delta
        if row < 0 or not 0 <= target < len(self.apps):
            return
        self.apps[row], self.apps[target] = self.apps[target], self.apps[row]
        self.mark_dirty()
        self.refresh(target)

    def save(self):
        try:
            write_config(self.port, self.baud, self.apps, self.obs, self.oled)
        except OSError as exc:
            QMessageBox.warning(self, "Save",
                                f"Could not save config.yaml:\n{exc}")
            return False
        self.dirty = False
        self.update_dirty_ui()
        self.set_status("Saved config.yaml")
        self.show_toast("Configuration saved · config.yaml", "success", 2600)
        return True

    def closeEvent(self, event):
        self._closing = True
        if self.dirty:
            box = QMessageBox(self)
            box.setWindowTitle("Unsaved changes")
            box.setText("Save changes to config.yaml before closing?")
            box.setIcon(QMessageBox.Question)
            box.setStandardButtons(
                QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
            box.setDefaultButton(QMessageBox.Save)
            choice = box.exec_()
            if choice == QMessageBox.Save:
                if not self.save():
                    self._closing = False
                    event.ignore()
                    return
            elif choice == QMessageBox.Cancel:
                self._closing = False
                event.ignore()
                return
        self.service_timer.stop()
        self.obs_timer.stop()
        self.obs_worker.stop()
        self.service_dot.stop()
        self.glass_dock.stop_motion()
        self.obs_chip._pulse_anim.stop()
        self.obs_chip._flash_anim.stop()
        self.obs_card._beam.stop()
        self.list._glow_anim.stop()
        if self._count_anim is not None:
            self._count_anim.stop()
            self._count_anim.deleteLater()
            self._count_anim = None
        self._clear_detail_effect()
        for toast in list(self._toasts):
            toast._on_closed = None
            toast._finish_close()
        self._toasts = []
        event.accept()


def main():
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv)
    app.setApplicationName("deckd")
    app.setStyle("Fusion")
    font = QFont(choose_font(), 10)
    font.setStyleStrategy(QFont.PreferAntialias)
    app.setFont(font)
    app.setStyleSheet(APP_STYLE)
    init_icon_theme()
    window = MainWindow()
    window.resize(1120, 720)
    window.show()
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
