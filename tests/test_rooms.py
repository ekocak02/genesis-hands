"""Acceptance for the room broker and, when configured, two real X11 rooms."""

import json
import os
from runpy import run_path
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from genesis_hands.rooms import RoomError, RoomPreferences, Rooms, Runtime


class PreferencesTest(unittest.TestCase):
    def test_example_seeds_only_missing_profiles(self):
        seed_profiles = run_path(str(Path(__file__).resolve().parents[1] / "examples" / "rooms_demo.py"))["seed_profiles"]

        with TemporaryDirectory(dir=os.environ.get("HANDS_ROOMS_SCRATCH")) as folder:
            runtime = Runtime(Path("/usr/bin/true"), Path("/usr/bin/true"))
            with Rooms(Path(folder), runtime) as rooms:
                rooms.save_preferences("a", RoomPreferences(prompt="owner", accent="#334455"))
                original = (Path(folder) / "profiles/a.json").read_bytes()
                seed_profiles(rooms)
                seed_profiles(rooms)
                self.assertEqual((Path(folder) / "profiles/a.json").read_bytes(), original)
                self.assertEqual(json.loads((Path(folder) / "profiles/b.json").read_bytes())["prompt"], "beta")

    def test_profile_is_only_presentation_data(self):
        self.assertEqual(RoomPreferences().shortcut, "ctrl+s")
        for bad in ({"layout": "shell"}, {"accent": "url(x)"}, {"prompt": "$(id)"},
                    {"shortcut": "exec"}, {"prompt": "x\n"}):
            with self.subTest(bad=bad), self.assertRaises(RoomError):
                RoomPreferences(**bad)


@unittest.skipUnless(os.environ.get("HANDS_ROOMS_XVFB"), "Provide a verified local Xvfb")
class RealRoomsTest(unittest.TestCase):
    def test_two_gui_rooms_terminal_readonly_and_handoff(self):
        runtime = Runtime(Path(os.environ["HANDS_ROOMS_XVFB"]), Path(os.environ["HANDS_ROOMS_WM"]))
        with TemporaryDirectory(dir=os.environ.get("HANDS_ROOMS_SCRATCH")) as folder:
            state = Path(folder)
            with Rooms(state, runtime) as rooms:
                rooms.save_preferences("a", RoomPreferences(prompt="bir", accent="#225588", layout="side",
                                                               shortcut="ctrl+s"))
                rooms.save_preferences("b", RoomPreferences(prompt="iki", accent="#884422", layout="stack",
                                                               shortcut="ctrl+enter"))
                a = rooms.open("a", app="editor")
                b = rooms.open("b", app="browser")
                self.assertNotEqual(a.namespaces["net"], b.namespaces["net"])
                self.assertEqual(a.agent.terminal().prompt, "bir")
                self.assertEqual(b.agent.terminal().prompt, "iki")
                self.assertTrue(a.agent.terminal().tty)
                self.assertTrue(b.agent.terminal().tty)
                self.assertEqual(a.agent.terminal("list").output, "(empty)")
                with self.assertRaises(RoomError):
                    a.agent.terminal("show", "../passwd")
                with self.assertRaises(RoomError):
                    a.agent.terminal("sh")
                observed = a.viewer.observe()
                self.assertGreater(len(observed.screen), 1024)
                self.assertFalse(hasattr(a.viewer, "type_text"))
                with self.assertRaises(RoomError):
                    a.agent.type_text("a text", expected_revision=b.viewer.observe().revision)
                a.agent.type_text("a text", expected_revision=observed.revision)
                b.agent.type_text("İkinci taslak", expected_revision=b.viewer.observe().revision)
                self.assertEqual(a.viewer.observe().text, "a text")
                self.assertEqual(b.viewer.observe().text, "İkinci taslak")
                self.assertNotEqual(a.viewer.observe().screen, observed.screen)
                a.agent.save_draft(expected_revision=a.viewer.observe().revision)
                b.agent.save_draft(expected_revision=b.viewer.observe().revision)
                self.assertEqual(a.viewer.observe().saved_text, "a text")
                self.assertEqual(b.viewer.observe().saved_text, "İkinci taslak")
                self.assertEqual(b.agent.terminal("show", "saved").output, "İkinci taslak")
                self.assertEqual(b.agent.terminal("count", "saved").output, "1 lines, 2 words, 14 bytes")
                a.agent.copy_draft(expected_revision=a.viewer.observe().revision)
                self.assertEqual(a.viewer.observe().clipboard_text, "a text")
                self.assertIsNone(b.viewer.observe().clipboard_text)
                b.agent.copy_draft(expected_revision=b.viewer.observe().revision)
                self.assertEqual(b.viewer.observe().clipboard_text, "İkinci taslak")
                self.assertEqual(a.viewer.observe().clipboard_text, "a text")
                agent_stale = a.viewer.observe().revision
                human = a.take_control()
                with self.assertRaises(RoomError):
                    a.agent.type_text("bad", expected_revision=agent_stale)
                human.click(325, 55, expected_revision=a.viewer.observe().revision)
                human.key("Home", expected_revision=a.viewer.observe().revision)
                human.input_text("Türkçe ", expected_revision=a.viewer.observe().revision)
                self.assertEqual(a.viewer.observe().text, "Türkçe a text")
                human.key("End", expected_revision=a.viewer.observe().revision)
                human.input_text(" human", expected_revision=a.viewer.observe().revision)
                self.assertEqual(a.viewer.observe().text, "Türkçe a text human")
                b.agent.type_text(" active", expected_revision=b.viewer.observe().revision)
                self.assertEqual(b.viewer.observe().text, "İkinci taslak active")
                human.disconnect()
                with self.assertRaises(RoomError):
                    human.type_text("bad", expected_revision=a.viewer.observe().revision)
                with self.assertRaises(RoomError):
                    a.agent.type_text("bad", expected_revision=a.viewer.observe().revision)
                a.release_control()
                with self.assertRaises(RoomError):
                    a.agent.type_text("bad", expected_revision=agent_stale)
                a.agent.type_text(" agent", expected_revision=a.viewer.observe().revision)
                self.assertEqual(a.viewer.observe().text, "Türkçe a text human agent")
                self.assertEqual(a.viewer.observe().control, "agent")
                a.close()
                reopened = rooms.open("a", app="editor")
                self.assertEqual(reopened.viewer.observe().text, "")
                self.assertIsNone(reopened.viewer.observe().saved_text)
                self.assertEqual(reopened.agent.terminal().prompt, "bir")
                self.assertEqual(reopened.preferences.shortcut, "ctrl+s")
                self.assertEqual(b.viewer.observe().text, "İkinci taslak active")
            self.assertEqual({p.name for p in (state / "profiles").iterdir()}, {"a.json", "b.json"})
            self.assertEqual(list((state / "scratch").iterdir()), [])


if __name__ == "__main__":
    unittest.main()
