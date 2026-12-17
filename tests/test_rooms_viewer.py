"""Accept the loopback viewer without opening the operator's browser/profile."""

from http.client import HTTPConnection
import json
import os
from runpy import run_path
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import sleep
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from genesis_hands.rooms import RoomError, Rooms, Runtime


LocalViewer = run_path(str(Path(__file__).resolve().parents[1] / "examples" / "rooms_viewer.py"))["LocalViewer"]

@unittest.skipUnless(os.environ.get("HANDS_ROOMS_XVFB"), "Provide a verified local Xvfb")
class ViewerTest(unittest.TestCase):
    def test_http_auth_and_real_operator_input(self):
        runtime = Runtime(Path(os.environ["HANDS_ROOMS_XVFB"]), Path(os.environ["HANDS_ROOMS_WM"]))
        with TemporaryDirectory(dir=os.environ.get("HANDS_ROOMS_SCRATCH")) as folder, Rooms(Path(folder), runtime) as rooms:
            a, b = rooms.open("a"), rooms.open("b", app="browser")
            with LocalViewer({"a":a,"b":b}, lease_seconds=1.3) as viewer:
                def call(path, data=None, *, auth=True, origin=None, host=None):
                    headers = {"Host": host or viewer.host}
                    if auth:
                        headers["Authorization"] = "Bearer " + viewer.token
                    if data is not None:
                        headers.update({"Content-Type":"application/json", "Origin":origin or viewer.origin})
                    with_connection = HTTPConnection("127.0.0.1", viewer.server.server_port, timeout=4)
                    try:
                        with_connection.request("GET" if data is None else "POST", path,
                                                None if data is None else json.dumps(data), headers=headers)
                        response = with_connection.getresponse()
                        raw = response.read()
                        decoded = json.loads(raw) if response.getheader("Content-Type") == "application/json" else raw
                        return response.status, decoded
                    finally:
                        with_connection.close()
                self.assertEqual(call("/", auth=False)[0], 200)
                self.assertEqual(call("/frame/a", auth=False)[0], 401)
                self.assertEqual(call("/frame/a", host="other.invalid")[0], 403)
                self.assertEqual(call("/control/a", {"action":"take"}, origin="http://other.invalid")[0], 403)
                a_frame = call("/frame/a")[1]
                self.assertEqual(a_frame["control"], "agent")
                self.assertTrue(a_frame["png"].startswith("iVBOR"))
                self.assertEqual(call("/control/a", {"action":"text", "revision":a_frame["revision"], "text":"ret"})[0], 409)
                self.assertEqual(call("/control/a", {"action":"take"})[0], 200)
                a_frame = call("/frame/a")[1]
                self.assertEqual(a_frame["control"], "human")
                self.assertEqual(call("/control/a", {"action":"click", "revision":a_frame["revision"], "x":330, "y":55})[0], 200)
                a_frame = call("/frame/a")[1]
                self.assertEqual(call("/control/a", {"action":"key", "revision":a_frame["revision"], "key":"Home"})[0], 200)
                a_frame = call("/frame/a")[1]
                self.assertEqual(call("/control/a", {"action":"text", "revision":a_frame["revision"], "text":"Türkçe giriş"})[0], 200)
                self.assertEqual(a.viewer.observe().text, "Türkçe giriş")
                self.assertNotEqual(a_frame["png"], call("/frame/a")[1]["png"])
                with self.assertRaises(RoomError):
                    a.agent.type_text("ret", expected_revision=a.viewer.observe().revision)
                b.agent.type_text("B çalışıyor", expected_revision=b.viewer.observe().revision)
                self.assertEqual(b.viewer.observe().text, "B çalışıyor")
                sleep(1.7)
                self.assertEqual(call("/frame/a")[1]["control"], "suspended")
                self.assertEqual(call("/control/a", {"action":"release"})[0], 200)
                self.assertEqual(a.viewer.observe().control, "agent")


if __name__ == "__main__":
    unittest.main()
