#!/usr/bin/env python3
"""Windows smoke test for the bundled deckd install (run via RUN-WINDOWS-TESTS.bat).

Tests the bundled Python/Qt runtime, config/serial auto-detect, simulation mode,
icon extraction, Start Menu discovery, daemon start/stop/restart, single-instance
mutex, Startup autostart, shortcuts, and the updated deckmon files.
Writes WINDOWS-TEST-REPORT.txt next to this script.
"""
import hashlib
import os
import subprocess
import sys
import time
import traceback
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
REPORT_PATH = BASE_DIR / "WINDOWS-TEST-REPORT.txt"
APPDATA = Path(os.environ.get("APPDATA") or (Path.home() / "AppData" / "Roaming"))
STARTUP = APPDATA / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
PROGRAMS = APPDATA / "Microsoft" / "Windows" / "Start Menu" / "Programs"
DECKMON = Path(r"C:\deckmon")

DECKMON_HASHES = {
    "deckmon.exe": "d0835b7707d15043f4ed755069d4452fc20c052318e51c7aaaef7d0e278c4bc8",
    "start-deckmon.bat": "88560289e6fa1693ab07c020b116e6c4219fa49f8767e0f574128201a8fa01cd",
    "deckmon-watchdog.ps1": "4be4d9183986f9b41bbef9f8e1abbf765aef28d744e3e6936e19387e3295682a",
    "deckmon-launcher.vbs": "c1ba93c70654fcab983a0cff35dfbd7ff5ae2981a57d1e8d95c0e884e9f660e1",
}
DECKMON_REQUIRED = list(DECKMON_HASHES) + [
    "adb.exe", "AdbWinApi.dll", "AdbWinUsbApi.dll",
    "adbkey", "adbkey.pub", "config.windows.json",
]

lines = []
results = []
_qt_app = None


def log(text=""):
    text = str(text)
    print(text, flush=True)
    lines.append(text)


def check(name, fn):
    log(f"[TEST] {name}")
    try:
        detail = fn() or ""
        if detail:
            log(f"  ok: {detail}")
        results.append((name, True, detail))
        return True
    except Exception as exc:
        tb = traceback.format_exc().strip().splitlines()
        last = tb[-1] if tb else repr(exc)
        results.append((name, False, last))
        log(f"  FAIL: {last}")
        return False


def test_runtime():
    import serial
    import yaml
    import PIL
    from PyQt5 import QtCore
    log(f"  python {sys.version.split()[0]} at {sys.executable}")
    log(f"  pyserial {serial.__version__}, PyYAML {yaml.__version__}, "
        f"Pillow {PIL.__version__}, Qt {QtCore.QT_VERSION_STR}")
    assert sys.version_info[:2] == (3, 12), "expected bundled Python 3.12"
    assert Path(sys.executable).resolve().is_relative_to(BASE_DIR.resolve()), \
        "tests must run with the bundled python.exe"
    return "bundled Python 3.12 + serial/yaml/PIL/PyQt5 import OK"


def test_config():
    import deck
    loaded = deck.load_config(deck.CONFIG_PATH)
    assert loaded, "load_config returned None"
    port, baud, apps, obs, oled = loaded
    log(f"  oled mode={oled['mode']}")
    log(f"  port={port!r} baud={baud} apps={len(apps)} "
        f"obs={obs['host']}:{obs['port']} password_set={bool(obs['password'])}")
    assert baud == 250000, f"unexpected baud {baud}"
    assert len(apps) >= 4, f"expected apps in config, got {len(apps)}"
    assert [a["name"] for a in apps][:2] == ["OpenCode", "Calculator"], \
        "unexpected apps order"
    resolved = deck.resolve_port(port)
    log(f"  resolve_port({port!r}) = {resolved!r}")
    from serial.tools import list_ports
    ports = list(list_ports.comports())
    log("  COM ports: " + (", ".join(
        f"{p.device} ({p.description})" for p in ports) or "none"))
    return f"{len(apps)} apps, port={resolved or 'no serial device attached'}"


def test_sim():
    script = BASE_DIR / "deck.py"
    # Navigate right 3x (OpenCode -> Calculator -> Files -> Record), press E on
    # the Record OBS action (does not launch a local app), then left to Files.
    proc = subprocess.run(
        [sys.executable, str(script), "--sim"],
        input=b"r\nr\nr\ne\nl\n",
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=20, cwd=str(BASE_DIR),
    )
    out = proc.stdout.decode("utf-8", "replace")
    err = proc.stderr.decode("utf-8", "replace")
    out_tail = " | ".join(out.strip().splitlines()[-6:])
    err_tail = " | ".join(err.strip().splitlines()[-3:])
    log(f"  stdout tail: {out_tail}")
    log(f"  stderr tail: {err_tail}")
    assert proc.returncode == 0, f"exit code {proc.returncode}"
    assert "PAGE:1|" in out, "missing PAGE line"
    assert "TFT:OpenCode|" in out, "missing initial TFT page"
    assert "IMG:64 (8192 bytes)" in out, "missing IMG line"
    assert "OBS:" in out, "missing OBS line"
    assert "PAGE:3|" in out and "TFT:Files|" in out, \
        "button input was not processed (expected final Files page)"
    return "sim mode printed PAGE/TFT/IMG/OBS, handled r/r/r/e/l, exited 0"


def test_screen_assets():
    """The helper the daemon starts to render icons and text."""
    import tempfile
    with tempfile.TemporaryDirectory() as cache:
        proc = subprocess.run(
            [sys.executable, str(BASE_DIR / "deck_assets.py"), "build",
             "--config", str(BASE_DIR / "config.yaml"), "--cache", cache],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=90)
        err = proc.stderr.decode("utf-8", "replace").strip()
        assert proc.returncode == 0, err.splitlines()[-1:] or proc.returncode
        pages = [n for n in os.listdir(cache) if n.endswith(".d4")]
        assert pages, "no page assets built"
        assert any(n.startswith("oled-font") for n in os.listdir(cache))
    return f"{len(pages)} pages rendered"


def test_qt_icons():
    global _qt_app
    import deck_gui
    from PyQt5.QtCore import QFileInfo
    from PyQt5.QtWidgets import QApplication, QFileIconProvider
    _qt_app = QApplication.instance() or QApplication([])
    provider = QFileIconProvider()
    windir = Path(os.environ.get("WINDIR", r"C:\Windows"))
    exe = None
    icon = None
    for name in ("notepad.exe", "cmd.exe", "mmc.exe"):
        candidate = windir / "System32" / name
        if candidate.exists():
            found = provider.icon(QFileInfo(str(candidate)))
            if not found.isNull():
                exe, icon = candidate, found
                break
    assert exe is not None and icon is not None, \
        "QFileIconProvider returned no icon for system exe"
    pm = icon.pixmap(32, 32)
    assert not pm.isNull() and pm.width() > 0, "null pixmap from icon"
    rel = deck_gui.save_icon(icon, "smoke-test-icon")
    saved = BASE_DIR / rel
    try:
        assert rel == "icons/smoke-test-icon.png", f"unexpected rel path {rel!r}"
        assert saved.is_file() and saved.stat().st_size > 100, "saved PNG missing"
    finally:
        try:
            saved.unlink()
        except OSError:
            pass
    theme, found = deck_gui.find_theme_icon({
        "name": "Notepad",
        "command": '"' + str(exe) + '"',
        "action": "",
    })
    assert not found.isNull(), "find_theme_icon failed for notepad.exe"
    assert str(exe).lower() in theme.lower(), f"unexpected theme_icon {theme!r}"
    fake = {
        "name": "SmokePreserve",
        "command": r'"C:\does-not-exist-deckd.exe"',
        "action": "",
        "icon": "icons/opencode.png",
        "theme_icon": "",
    }
    assert (BASE_DIR / "icons" / "opencode.png").is_file()
    placeholder = deck_gui.refresh_icon(fake)
    assert placeholder is False, "existing non-placeholder icon was replaced"
    assert fake["icon"] == "icons/opencode.png", "icon path changed"
    return "QFileIconProvider, save_icon, find_theme_icon, preserve-icon OK"


def test_installed_apps():
    import deck_gui
    apps = deck_gui.installed_apps()
    names = [a["name"] for a in apps]
    log(f"  found {len(apps)} Start Menu apps")
    log("  sample: " + ", ".join(names[:12]))
    assert len(apps) > 0, "installed_apps returned 0 entries"
    assert any(name.lower() == "deckd" for name in names), \
        "Start Menu deckd shortcut not listed"
    matches = [a for a in apps if "opencode" in a["name"].lower()]
    if matches:
        target = matches[0]["target"]
        log(f"  OpenCode target: {target}")
        assert Path(target).exists(), f"OpenCode target missing: {target}"
        if _qt_app is not None:
            icon = deck_gui.resolve_icon(matches[0]["icon"])
            assert not icon.isNull(), "OpenCode shortcut icon is null"
    return f"{len(apps)} apps via Start Menu, deckd listed"


def test_service():
    import deck_gui
    before_status = deck_gui.service_status()
    log(f"  initial: status={before_status} pid={deck_gui._windows_pid()}")
    try:
        ok, detail = deck_gui.windows_service_action("stop")
        assert ok, f"stop failed: {detail}"
        assert deck_gui.service_status() == "stopped", "status not stopped"
        assert not os.path.exists(deck_gui.PID_PATH), "deckd.pid not removed"
        ok, detail = deck_gui.windows_service_action("start")
        assert ok, f"start failed: {detail}"
        pid = deck_gui._windows_pid()
        assert pid and deck_gui._windows_pid_alive(pid), \
            f"daemon not alive after start (pid={pid})"
        assert deck_gui._windows_mutex_exists(), \
            "daemon mutex not found after start"
        assert deck_gui.service_status() == "running", "status not running"
        time.sleep(1.5)
        assert deck_gui._windows_pid_alive(pid), \
            "daemon exited shortly after start"
        proc = subprocess.run(
            [sys.executable, str(BASE_DIR / "deck.py")],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=15, cwd=str(BASE_DIR),
        )
        combined = (proc.stdout + proc.stderr).decode("utf-8", "replace")
        assert "already running" in combined, \
            f"single-instance check failed: {combined[:200]!r}"
        ok, detail = deck_gui.windows_service_action("restart")
        assert ok, f"restart failed: {detail}"
        pid2 = deck_gui._windows_pid()
        assert pid2 and pid2 != pid and deck_gui._windows_pid_alive(pid2), \
            "restart did not replace the running pid"
        log_path = Path(deck_gui.LOG_PATH)
        assert log_path.is_file() and log_path.stat().st_size > 0, \
            "deckd.log missing/empty"
        tail = log_path.read_text(
            encoding="utf-8", errors="replace").strip().splitlines()[-3:]
        log("  deckd.log tail: " + " | ".join(tail))
        if before_status != "running":
            ok, detail = deck_gui.windows_service_action("stop")
            assert ok, f"final stop failed: {detail}"
            assert deck_gui.service_status() == "stopped", \
                "daemon left running"
            assert not deck_gui._windows_mutex_exists(), \
                "mutex remains after stop"
            Path(deck_gui.PID_PATH).write_text("999999", encoding="ascii")
            ok, detail = deck_gui.windows_service_action("stop")
            assert ok, f"stale pid cleanup failed: {detail}"
            assert not os.path.exists(deck_gui.PID_PATH), \
                "stale deckd.pid was not removed"
        else:
            log("  leaving daemon running (it was running before the test)")
    finally:
        try:
            if before_status == "running":
                if deck_gui.service_status() != "running":
                    deck_gui.windows_service_action("start")
            elif deck_gui.service_status() != "stopped":
                deck_gui.windows_service_action("stop")
        except Exception as exc:
            log(f"  cleanup warning: {exc}")
    return f"start/stop/restart + mutex OK, final={deck_gui.service_status()}"


def test_autostart():
    import deck_gui
    path = Path(deck_gui._windows_autostart_path())
    original = path.read_bytes() if path.exists() else None
    try:
        ok, detail = deck_gui.windows_set_autostart(False)
        assert ok, f"disable failed: {detail}"
        assert not path.exists(), "VBS still exists after disable"
        assert deck_gui.service_enabled() is False, "service_enabled still true"
        ok, detail = deck_gui.windows_set_autostart(True)
        assert ok, f"enable failed: {detail}"
        data = path.read_bytes()
        if data.startswith((b"\xff\xfe", b"\xfe\xff")):
            text = data.decode("utf-16")
        else:
            text = data.decode("utf-8", "replace")
        assert "pythonw.exe" in text and "deck.py" in text, text
        assert "\r\n" in text, "autostart VBS did not use CRLF"
        assert "\n" not in text.replace("\r\n", ""), "autostart VBS has bare LF"
        assert 'sh.Run """' in text, "VBS quoting was not doubled"
        assert deck_gui.service_enabled() is True, "service_enabled false"
        log(f"  {path}")
        log("  " + text.strip().replace("\r\n", " | "))
    finally:
        if original is None:
            deck_gui.windows_set_autostart(False)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(original)
    return "enable/disable + CRLF + quoting OK, original state restored"


def test_files_and_crlf():
    required = [
        "deck.py", "deck_gui.py", "obs_client.py", "config.yaml",
        "deck_assets.py", "deck_proto.py", "deck_oled.py",
        "icons/deckd.svg", "icons/glyphs/app.svg",
        "python/Lib/site-packages/PyQt5/QtSvg.pyd",
        "python/python.exe", "python/pythonw.exe", "python/python312._pth",
        "python/python312.dll", "python/vcruntime140.dll",
        "python/vcruntime140_1.dll",
        "python/Lib/site-packages/PyQt5/QtCore.pyd",
        "python/Lib/site-packages/PyQt5/Qt5/bin/Qt5Core.dll",
        "python/Lib/site-packages/PyQt5/Qt5/plugins/platforms/qwindows.dll",
        "python/Lib/site-packages/serial/__init__.py",
        "python/Lib/site-packages/yaml/__init__.py",
        "python/Lib/site-packages/PIL/__init__.py",
        "icons/deckd.png", "icons/opencode.png", "deckd.ico",
        "deckd-launcher.vbs", "deckd-gui.vbs", "SETUP-AUTOSTART.bat",
        "setup-autostart.ps1", "REMOVE-AUTOSTART.bat",
        "uninstall-autostart.ps1", "README-WINDOWS.txt",
        "RUN-WINDOWS-TESTS.bat", "windows_smoke_test.py",
        "HANDOFF-WINDOWS-TEST.md",
    ]
    missing = [name for name in required if not (BASE_DIR / name).exists()]
    assert not missing, f"missing files: {missing}"
    for name in ("SETUP-AUTOSTART.bat", "REMOVE-AUTOSTART.bat",
                 "RUN-WINDOWS-TESTS.bat", "deckd-launcher.vbs",
                 "deckd-gui.vbs", "setup-autostart.ps1",
                 "uninstall-autostart.ps1"):
        data = (BASE_DIR / name).read_bytes()
        assert b"\r\n" in data, f"{name} lacks CRLF"
        assert b"\n" not in data.replace(b"\r\n", b""), \
            f"{name} has bare LF"
    for path in (STARTUP / "deckd-autostart.vbs", PROGRAMS / "deckd.lnk",
                 STARTUP / "deckmon.lnk"):
        assert path.exists(), f"missing {path}"
    log(f"  Startup: {STARTUP / 'deckd-autostart.vbs'}")
    log(f"  Start Menu: {PROGRAMS / 'deckd.lnk'}")
    return f"{len(required)} files present, scripts CRLF, shortcuts present"


def test_deckmon():
    missing = [name for name in DECKMON_REQUIRED
               if not (DECKMON / name).is_file()]
    assert not missing, f"missing C:\\deckmon files: {missing}"
    for name, expected in DECKMON_HASHES.items():
        actual = hashlib.sha256((DECKMON / name).read_bytes()).hexdigest()
        assert actual == expected, f"{name} hash mismatch: {actual}"
    bat = (DECKMON / "start-deckmon.bat").read_bytes()
    assert b"\r\n" in bat and b"\n" not in bat.replace(b"\r\n", b""), \
        "start-deckmon.bat is not CRLF"
    proc = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq deckmon.exe"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15,
    )
    running = b"deckmon.exe" in proc.stdout.lower()
    log(f"  deckmon.exe running now: {running}")
    return "C:\\deckmon v5.1 hashes + CRLF OK (not modified)"


def main():
    log("deckd Windows smoke test")
    log(f"date: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    log(f"kit:  {BASE_DIR}")
    log("")
    tests = [
        ("bundled runtime imports", test_runtime),
        ("config + serial auto-detect", test_config),
        ("daemon --sim", test_sim),
        ("screen assets", test_screen_assets),
        ("PyQt5 + icon helpers", test_qt_icons),
        ("Start Menu app discovery", test_installed_apps),
        ("daemon start/stop/restart + mutex", test_service),
        ("Startup autostart VBS", test_autostart),
        ("files, CRLF, shortcuts", test_files_and_crlf),
        ("deckmon update present", test_deckmon),
    ]
    for name, fn in tests:
        check(name, fn)
    passed = sum(1 for _name, ok, _detail in results if ok)
    failed = len(results) - passed
    log("")
    log(f"SUMMARY: {passed} passed, {failed} failed")
    if failed:
        log("FAILED:")
        for name, ok, detail in results:
            if not ok:
                log(f" - {name}: {detail}")
    try:
        REPORT_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Report written to {REPORT_PATH}")
    except OSError as exc:
        print(f"could not write report: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
