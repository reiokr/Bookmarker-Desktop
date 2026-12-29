"""MPRIS2 controller: launches a tiny helper process so KDE/GNOME media widgets and keys work."""
from __future__ import annotations

import json
import os
import sys
from typing import Any

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from . import paths


class MprisBridge(QObject):
    play = Signal()
    pause = Signal()
    play_pause = Signal()
    next = Signal()
    previous = Signal()
    stop = Signal()
    seek = Signal(int)            # microseconds offset
    set_position = Signal(int)    # microseconds absolute
    set_volume = Signal(float)    # 0..1
    raise_window = Signal()
    quit = Signal()


class MprisService:
    """Spawns the MPRIS helper when the player opens and forwards state/actions."""

    def __init__(self, bridge: MprisBridge):
        self.bridge = bridge
        self._proc: QProcess | None = None
        self._buf = b""
        self._state: dict[str, Any] = {
            "status": "Stopped",
            "title": "",
            "artist": "",
            "length_us": 0,
            "art_url": "",
            "can_next": False,
            "can_prev": False,
            "volume": 0.8,
        }
        self._enabled = (
            os.environ.get("BOOKMARKER_DISABLE_MPRIS", "") != "1"
            and bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS"))
        )

    def start(self) -> bool:
        if not self._enabled:
            return False
        if self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning:
            return True
        proc = QProcess()
        env = QProcessEnvironment.systemEnvironment()
        root = str(paths.project_root())
        old_pp = env.value("PYTHONPATH", "")
        env.insert("PYTHONPATH", root + (os.pathsep + old_pp if old_pp else ""))
        proc.setProcessEnvironment(env)
        proc.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        proc.readyReadStandardOutput.connect(self._on_stdout)
        proc.errorOccurred.connect(lambda *_: None)
        proc.finished.connect(lambda *_: None)
        proc.start(sys.executable, ["-m", "bookmarker_desktop.mpris_helper"])
        if not proc.waitForStarted(1000):
            return False
        self._proc = proc
        # push current state right away
        for key, value in self._state.items():
            self._write({"cmd": "state", key: value})
        return True

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            self._write_to(proc, {"cmd": "quit"})
            proc.closeWriteChannel()
            if not proc.waitForFinished(400):
                proc.terminate()
                if not proc.waitForFinished(300):
                    proc.kill()
        except Exception:  # noqa: BLE001
            pass
        try:
            proc.deleteLater()
        except Exception:  # noqa: BLE001
            pass

    def state(self) -> dict[str, Any]:
        return dict(self._state)

    def update_state(self, **changes: Any) -> None:
        changed = False
        for key, value in changes.items():
            if key in self._state and self._state[key] != value:
                self._state[key] = value
                changed = True
        if changed:
            msg = {"cmd": "state"}
            msg.update(changes)
            self._write(msg)

    def _write(self, msg: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.state() == QProcess.ProcessState.NotRunning:
            return
        self._write_to(proc, msg)

    @staticmethod
    def _write_to(proc: QProcess, msg: dict[str, Any]) -> None:
        try:
            proc.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
        except Exception:  # noqa: BLE001
            pass

    def _on_stdout(self) -> None:
        proc = self._proc
        if proc is None:
            return
        data = bytes(proc.readAllStandardOutput())
        if not data:
            return
        self._buf += data
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            try:
                msg = json.loads(line.decode("utf-8"))
            except Exception:  # noqa: BLE001
                continue
            self._dispatch(msg)

    def _dispatch(self, msg: dict[str, Any]) -> None:
        action = msg.get("action")
        if action == "play":
            self.bridge.play.emit()
        elif action == "pause":
            self.bridge.pause.emit()
        elif action == "play_pause":
            self.bridge.play_pause.emit()
        elif action == "next":
            self.bridge.next.emit()
        elif action == "previous":
            self.bridge.previous.emit()
        elif action == "stop":
            self.bridge.stop.emit()
        elif action == "seek":
            self.bridge.seek.emit(int(msg.get("offset", 0)))
        elif action == "set_position":
            self.bridge.set_position.emit(int(msg.get("position", 0)))
        elif action == "set_volume":
            try:
                self.bridge.set_volume.emit(float(msg.get("volume", 0.8)))
            except (TypeError, ValueError):
                pass
        elif action == "raise":
            self.bridge.raise_window.emit()
        elif action == "quit":
            self.bridge.quit.emit()
