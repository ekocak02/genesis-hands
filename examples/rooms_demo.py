"""Drive two isolated GUI rooms through a local terminal, or replay a fixed demo."""

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from genesis_hands.rooms import RoomError, RoomPreferences, Rooms, Runtime


HELP = """show a|b        save a PNG and read the current draft and revision
terminal a|b [status|list|show NAME|count NAME]
                run a fixed workspace action in the private PTY
agent a|b TEXT  send keyboard input using the last observed revision
take a|b        acquire human control
human a|b TEXT  send keyboard input as the current human controller
save a|b        use the room's configured keyboard shortcut
disconnect a|b  leave the room paused
release a|b     explicitly return control to the agent
quit            close both rooms"""


class Session:
    def __init__(self, rooms, directory):
        self.rooms = rooms
        self.directory = directory
        self.snapshots = {}
        self.humans = {}
        self.sequence = 0
        self.run_id = uuid4().hex[:8]

    def _controller(self, room, mode, name):
        if mode == "human":
            if name not in self.humans:
                raise RoomError("Acquire human control first")
            return self.humans[name]
        return room.agent

    def _seen(self, name):
        if name not in self.snapshots:
            raise RoomError("Observe this room before an edit")
        return self.snapshots[name]

    def command(self, line):
        parts = line.strip("\r\n").split(" ", 2)
        if parts[0] in ("", "help"):
            return {"commands": HELP.splitlines()}
        if parts[0] == "quit":
            return None
        if len(parts) < 2 or parts[1] not in self.rooms:
            raise RoomError("Choose room a or b")
        verb, name = parts[:2]
        room = self.rooms[name]
        payload = {"room": name, "command": verb}
        if verb == "show":
            shot = room.viewer.observe()
            self.snapshots[name] = shot
            self.sequence += 1
            path = self.directory / f"{self.run_id}-{self.sequence:02d}-{name}.png"
            with path.open("xb") as stream:
                stream.write(shot.screen)
            return payload | {"screen": str(path), "revision": shot.revision, "control": shot.control,
                              "text": shot.text, "saved": shot.saved_text}
        if verb == "terminal":
            controller = self._controller(room, "human" if name in self.humans else "agent", name)
            operation, *names = parts[2].split() if len(parts) == 3 else ["status"]
            if len(names) > 1:
                raise RoomError("Supply at most one workspace file name")
            return payload | asdict(controller.terminal(operation, names[0] if names else None))
        if verb == "take":
            self.humans[name] = room.take_control()
        elif verb == "disconnect":
            self._controller(room, "human", name).disconnect()
            self.humans.pop(name)
        elif verb == "release":
            room.release_control()
            self.humans.pop(name, None)
        elif verb in ("human", "agent"):
            if len(parts) != 3:
                raise RoomError("Supply the text to type")
            self._controller(room, verb, name).type_text(parts[2], expected_revision=self._seen(name).revision)
        elif verb == "save":
            seen = self._seen(name)
            self._controller(room, seen.control, name).save_draft(expected_revision=seen.revision)
        else:
            raise RoomError("Unknown command. Try help")
        return payload | {"ok": True}


_DEMO = ("terminal a", "terminal b", "show a", "agent a Türkçe çalışma belgesi", "show b", "agent b İkinci odanın taslağı",
         "take a", "show a", "human a  kullanıcı ekledi", "show b", "agent b  çalışmaya devam etti", "show a",
         "save a", "show a", "disconnect a", "show a", "release a", "show a", "agent a  ajan devam etti",
         "show a", "show b")


def seed_profiles(rooms):
    rooms.save_preferences("a", RoomPreferences(prompt="alpha", accent="#245887", layout="side", shortcut="ctrl+s"),
                           replace=False)
    rooms.save_preferences("b", RoomPreferences(prompt="beta", accent="#91542d", layout="stack", shortcut="ctrl+enter"),
                           replace=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xvfb", type=Path, required=True)
    parser.add_argument("--wm", type=Path, required=True)
    parser.add_argument("--directory", type=Path, required=True, help="Existing directory for the profile and PNG output")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--demo", action="store_true", help="Run a fixed synthetic workflow")
    mode.add_argument("--viewer", action="store_true", help="Open a loopback endpoint for the trusted human operator")
    args = parser.parse_args()
    directory = args.directory.resolve(strict=True)
    state = directory / "state"
    state.mkdir(mode=0o700, exist_ok=True)
    with Rooms(state, Runtime(args.xvfb.resolve(strict=True), args.wm.resolve(strict=True))) as rooms:
        seed_profiles(rooms)
        active = {"a": rooms.open("a", app="editor"), "b": rooms.open("b", app="browser")}
        if args.viewer:
            from threading import Event

            from examples.rooms_viewer import LocalViewer

            with LocalViewer(active) as viewer:
                print(viewer.url, flush=True)
                print("Yerel görüntüleyiciyi durdurmak için Ctrl+C.", file=sys.stderr)
                try:
                    Event().wait()
                except KeyboardInterrupt:
                    pass
            return
        session = Session(active, directory)
        if not args.demo:
            print(HELP, file=sys.stderr)
        for line in _DEMO if args.demo else sys.stdin:
            try:
                result = session.command(line)
            except RoomError as error:
                if args.demo:
                    raise
                result = {"error": str(error)}
            if result is None:
                break
            print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
