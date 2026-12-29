"""Standalone MPRIS2 helper process (runs its own GLib loop; no Qt dependency).

Communicates with the native app over stdin/stdout JSON lines:
  app -> helper: {"cmd":"state", ...fields...}
  helper -> app: {"action":"play"|"pause"|"play_pause"|"next"|"previous"|"stop"|"seek"|"set_position"|"set_volume"|"raise"|"quit", ...}
"""
from __future__ import annotations

import json
import os
import sys

try:
    import dbus
    import dbus.service
    import dbus.mainloop.glib
    from gi.repository import GLib
except Exception:  # noqa: BLE001
    sys.exit(0)

BASE_NAME = "org.mpris.MediaPlayer2.bookmarker"


def send(obj: dict) -> None:
    try:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()
    except Exception:  # noqa: BLE001
        pass


class Service(dbus.service.Object):
    def __init__(self, bus):
        super().__init__(bus, "/org/mpris/MediaPlayer2")
        self.state = {
            "status": "Stopped",
            "title": "",
            "artist": "",
            "length_us": 0,
            "art_url": "",
            "can_next": False,
            "can_prev": False,
            "volume": 0.8,
        }

    # ---- org.mpris.MediaPlayer2 ----
    @dbus.service.method("org.mpris.MediaPlayer2", in_signature="", out_signature="")
    def Raise(self):
        send({"action": "raise"})

    @dbus.service.method("org.mpris.MediaPlayer2", in_signature="", out_signature="")
    def Quit(self):
        send({"action": "quit"})

    # ---- org.mpris.MediaPlayer2.Player ----
    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="", out_signature="")
    def Play(self):
        send({"action": "play"})

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="", out_signature="")
    def Pause(self):
        send({"action": "pause"})

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="", out_signature="")
    def PlayPause(self):
        send({"action": "play_pause"})

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="", out_signature="")
    def Stop(self):
        send({"action": "stop"})

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="", out_signature="")
    def Next(self):
        send({"action": "next"})

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="", out_signature="")
    def Previous(self):
        send({"action": "previous"})

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="x", out_signature="")
    def Seek(self, offset):
        send({"action": "seek", "offset": int(offset)})

    @dbus.service.method("org.mpris.MediaPlayer2.Player", in_signature="ox", out_signature="")
    def SetPosition(self, track_id, position):
        send({"action": "set_position", "position": int(position)})

    # ---- org.freedesktop.DBus.Properties ----
    def _metadata(self):
        st = self.state
        return dbus.Dictionary(
            {
                "mpris:trackid": dbus.ObjectPath("/org/mpris/MediaPlayer2/Track/1"),
                "mpris:length": dbus.Int64(int(st.get("length_us") or 0)),
                "xesam:title": dbus.String(str(st.get("title") or "")),
                "xesam:artist": dbus.Array([dbus.String(str(st.get("artist") or ""))], signature="s"),
                "mpris:artUrl": dbus.String(str(st.get("art_url") or "")),
            },
            signature="sv",
        )

    def _player_props(self):
        st = self.state
        return {
            "PlaybackStatus": dbus.String(str(st.get("status") or "Stopped")),
            "LoopStatus": dbus.String("None"),
            "Rate": dbus.Double(1.0),
            "Shuffle": dbus.Boolean(False),
            "Metadata": self._metadata(),
            "Volume": dbus.Double(float(st.get("volume") or 0.8)),
            "Position": dbus.Int64(0),
            "MinimumRate": dbus.Double(0.5),
            "MaximumRate": dbus.Double(2.0),
            "CanGoNext": dbus.Boolean(bool(st.get("can_next"))),
            "CanGoPrevious": dbus.Boolean(bool(st.get("can_prev"))),
            "CanPlay": dbus.Boolean(True),
            "CanPause": dbus.Boolean(True),
            "CanSeek": dbus.Boolean(True),
            "CanControl": dbus.Boolean(True),
        }

    def _root_props(self):
        return {
            "CanQuit": dbus.Boolean(True),
            "CanRaise": dbus.Boolean(True),
            "HasTrackList": dbus.Boolean(False),
            "Identity": dbus.String("Bookmarker"),
            "DesktopEntry": dbus.String("bookmarker-desktop"),
            "SupportedUriSchemes": dbus.Array([], signature="s"),
            "SupportedMimeTypes": dbus.Array([], signature="s"),
        }

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="ss", out_signature="v")
    def Get(self, iface, prop):
        if str(iface) == "org.mpris.MediaPlayer2":
            return self._root_props().get(str(prop), dbus.String(""))
        return self._player_props().get(str(prop), dbus.String(""))

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="s", out_signature="a{sv}")
    def GetAll(self, iface):
        if str(iface) == "org.mpris.MediaPlayer2":
            return self._root_props()
        return self._player_props()

    @dbus.service.method("org.freedesktop.DBus.Properties", in_signature="ssv", out_signature="")
    def Set(self, iface, prop, value):
        if str(iface) == "org.mpris.MediaPlayer2.Player" and str(prop) == "Volume":
            try:
                send({"action": "set_volume", "volume": float(value)})
            except Exception:  # noqa: BLE001
                pass

    @dbus.service.signal("org.freedesktop.DBus.Properties", signature="sa{sv}as")
    def PropertiesChanged(self, iface, changed, invalidated):
        pass

    def apply_state(self, msg: dict) -> None:
        changed: dict = {}
        keys = ("status", "title", "artist", "length_us", "art_url", "can_next", "can_prev", "volume")
        for k in keys:
            if k in msg and self.state.get(k) != msg[k]:
                self.state[k] = msg[k]
                changed[k] = msg[k]
        if not changed:
            return
        props: dict = {}
        if "status" in changed:
            props["PlaybackStatus"] = dbus.String(str(self.state["status"]))
        if "can_next" in changed:
            props["CanGoNext"] = dbus.Boolean(bool(self.state["can_next"]))
        if "can_prev" in changed:
            props["CanGoPrevious"] = dbus.Boolean(bool(self.state["can_prev"]))
        if "volume" in changed:
            props["Volume"] = dbus.Double(float(self.state["volume"] or 0.8))
        if {"title", "artist", "length_us", "art_url"} & set(changed):
            props["Metadata"] = self._metadata()
        try:
            self.PropertiesChanged(
                "org.mpris.MediaPlayer2.Player",
                dbus.Dictionary(props, signature="sv"),
                dbus.Array([], signature="s"),
            )
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    try:
        dbus.mainloop.glib.threads_init()
        dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
        bus = dbus.SessionBus()
        name_obj = None
        try:
            name_obj = dbus.service.BusName(BASE_NAME, bus, do_not_queue=True)
        except Exception:  # noqa: BLE001
            try:
                name_obj = dbus.service.BusName(f"{BASE_NAME}.instance{os.getpid()}", bus, do_not_queue=True)
            except Exception:  # noqa: BLE001
                return 0
        svc = Service(bus)
        loop = GLib.MainLoop()
        buf = {"data": b""}
        stdin_fd = sys.stdin.fileno()

        def on_stdin(fd, _cond):
            try:
                data = os.read(fd, 4096)
            except OSError:
                data = b""
            if not data:
                loop.quit()
                return False
            buf["data"] += data
            while b"\n" in buf["data"]:
                line, buf["data"] = buf["data"].split(b"\n", 1)
                try:
                    msg = json.loads(line.decode("utf-8"))
                except Exception:  # noqa: BLE001
                    continue
                if msg.get("cmd") == "state":
                    svc.apply_state(msg)
                elif msg.get("cmd") == "quit":
                    loop.quit()
                    return False
            return True

        GLib.io_add_watch(stdin_fd, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP, on_stdin)
        # Keep a reference to the bus name for the lifetime of the loop
        _ = name_obj
        send({"ready": True})
        loop.run()
    except Exception as exc:  # noqa: BLE001
        send({"error": str(exc)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
