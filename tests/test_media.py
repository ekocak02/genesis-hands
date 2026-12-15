import csv
from io import BytesIO, StringIO
from importlib.util import find_spec
import math
import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
import wave

from genesis_hands.core import Engine, HandsError
from genesis_hands.media import CsvOrders, GStreamerWav, PngResize, PyAvWav, SqliteOrders, SrtToWebVtt, VideoFrame


ORDERS = ('sku;şehir;fiyat;adet;durum;not\r\n'
          '000002;Iğdır;24,55;2;onaylı;"şişe; büyük\nİkinci satır."\r\n'
          '000001;Şırnak;20,00;1;bekle;\r\n'
          '000000;İzmir;1,01;3;onaylı;\\N\r\n'
          '000003;Çorum;1,10;1;onaylı;\r\n').encode()
DATA_PARAMS = {"delimiter": ";", "status": "onaylı"}
GST = "/usr/bin/gst-launch-1.0"


def waveform(frequency, *, length=48_000, rate=48_000):
    output = BytesIO()
    with wave.open(output, "wb") as stream:
        stream.setparams((2, 2, rate, 0, "NONE", "not compressed"))
        frames = bytearray()
        for index in range(length):
            value = round(math.sin(2 * math.pi * frequency * index / rate) * 9000)
            frames.extend(struct.pack("<hh", value, value))
        stream.writeframes(frames)
    return output.getvalue()


class DataTests(unittest.TestCase):
    def test_two_providers_match_turkish_csv_types_order_and_totals(self):
        first, second = CsvOrders(), SqliteOrders()
        self.assertNotEqual((first.name, first.version), (second.name, second.version))
        inputs = {"orders": ORDERS}
        rendered = first.render(inputs, DATA_PARAMS)
        self.assertEqual(second.render(inputs, DATA_PARAMS), rendered)
        rows = list(csv.reader(StringIO(rendered["table.csv"].decode(), newline="")))
        self.assertEqual(rows[1], ["000002", "Iğdır", "2455", "2", "4910", "şişe; büyük\nİkinci satır."])
        self.assertEqual(rows[2], ["000000", "İzmir", "101", "3", "303", r"\N"])
        self.assertEqual(rows[3], ["000003", "Çorum", "110", "1", "110", ""])
        for provider in (first, second):
            self.assertEqual(provider.verify(inputs, DATA_PARAMS, rendered)["total_cents"], 5323)
            mutated = {"table.csv": rendered["table.csv"].replace(b"4910", b"4909")}
            with self.assertRaises(ValueError):
                provider.verify(inputs, DATA_PARAMS, mutated)

    def test_rejects_bad_amount_duplicate_id_unknown_param_and_broken_quotes(self):
        for provider in (CsvOrders(), SqliteOrders()):
            for raw, params in (
                (ORDERS.replace(b"1,01", b"1,0"), DATA_PARAMS),
                (ORDERS.replace(b"000003", b"000002"), DATA_PARAMS),
                (ORDERS, DATA_PARAMS | {"path": "ignored"}),
                (ORDERS + b'000005;A;1,00;1;onayl\xc4\xb1;"unterminated', DATA_PARAMS),
            ):
                with self.subTest(provider=provider.name, params=params), self.assertRaises(ValueError):
                    provider.render({"orders": raw}, params)


class EngineTests(unittest.TestCase):
    def test_switch_rejects_old_previews_and_publishes_only_after_fresh_preview(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.csv"
            source.write_bytes(ORDERS)
            first, replacement = CsvOrders(), SqliteOrders()
            host = Engine(root, providers=[first, replacement], allow_new=True)
            request = {"key": "orders", "provider": first.name, "inputs": {"orders": source.name},
                       "target": "converted", "params": DATA_PARAMS}
            old = host.preview(request)
            self.assertEqual(sorted(path.name for path in root.iterdir()), [source.name])
            substituted = Engine(root, providers=[replacement], allow_new=True)
            with self.assertRaises(HandsError):
                substituted.apply(old)
            modified = old | {"request": request | {"provider": replacement.name}}
            with self.assertRaises(HandsError):
                host.apply(modified)
            self.assertFalse((root / "converted").exists())
            fresh_request = request | {"provider": replacement.name}
            fresh = substituted.preview(fresh_request)
            self.assertNotEqual(fresh["approval"], old["approval"])
            receipt = substituted.apply(fresh)
            self.assertEqual(receipt["status"], "completed")
            self.assertEqual(receipt["verification"]["total_cents"], 5323)
            expected = first.render({"orders": ORDERS}, DATA_PARAMS)["table.csv"]
            self.assertEqual((root / "converted/table.csv").read_bytes(), expected)
            self.assertEqual(source.read_bytes(), ORDERS)

    @unittest.skipUnless(find_spec("genesis_senses"), "Senses is optional")
    def test_senses_reads_published_csv_and_turkish_cue_with_revision(self):
        from hashlib import sha256
        from genesis_senses import run
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "orders.csv").write_bytes(ORDERS)
            (root / "source.srt").write_text("1\n00:00:00,250 --> 00:00:01,100\nİstanbul, Iğdır.\n", encoding="utf-8")
            for provider, role, file, leaf, params, selector, value in (
                (CsvOrders(), "orders", "orders.csv", "table.csv", DATA_PARAMS, {"row": 2, "column": "sku"}, "000002"),
                (SrtToWebVtt(), "subtitles", "source.srt", "subtitles.vtt", {"offset_ms": 250},
                 {"kind": "subtitle"}, "İstanbul, Iğdır."),
            ):
                engine = Engine(root, providers=[provider], allow_new=True)
                request = {"key": role, "provider": provider.name, "inputs": {role: file},
                           "target": role, "params": params}
                receipt = engine.apply(engine.preview(request))
                self.assertEqual(receipt["status"], "completed")
                path = role + "/" + leaf
                evidence = run("extract", {"source": {"id": role, "path": path}, "selector": selector}, root=root)
                self.assertTrue(evidence["ok"])
                self.assertEqual(evidence["source"]["revision"], sha256((root / path).read_bytes()).hexdigest())
                self.assertEqual(evidence["observations"][0]["value"], value)
                if role == "subtitles":
                    self.assertEqual(evidence["observations"][0]["location"], {"start_ms": 500, "end_ms": 1350})


class SubtitleTests(unittest.TestCase):
    def test_turkish_subtitle_text_bounds_and_negative_cases(self):
        data = ("1\r\n00:00:00,250 --> 00:00:01,100\r\nİstanbul & Iğdır.\r\n"
                "\r\n2\r\n00:00:01,150 --> 00:00:02,250\r\nŞırnak.\r\nÇığ ve üzüm.\r\n").encode("utf-8-sig")
        provider = SrtToWebVtt()
        source = {"subtitles": data}
        params = {"offset_ms": 250}
        outputs = provider.render(source, params)
        vtt = outputs["subtitles.vtt"]
        self.assertIn("İstanbul &amp; Iğdır.".encode(), vtt)
        self.assertIn(b"00:00:00.500 --> 00:00:01.350", vtt)
        self.assertIn(b"00:00:01.400 --> 00:00:02.500", vtt)
        self.assertEqual(provider.verify(source, params, outputs)["cues"], 2)
        for candidate in (vtt.replace(b"01.350", b"01.351"), vtt.replace(b"amp;", b"lt;"), vtt+b"NOTE hidden\n"):
            with self.assertRaises(ValueError):
                provider.verify(source, params, {"subtitles.vtt": candidate})
        with self.assertRaises(ValueError):
            provider.render(source, {"offset_ms": -500})
        with self.assertRaises(ValueError):
            provider.render({"subtitles": data.replace(b"00:00:01,100", b"00:00:00,100")}, params)


@unittest.skipUnless(find_spec("PIL"), "Pillow is optional")
class ImageTests(unittest.TestCase):
    def test_rgba_png_resize_and_metadata_are_verified(self):
        from PIL import Image, PngImagePlugin
        buffer = BytesIO()
        original = Image.new("RGBA", (32, 24), (50, 100, 190, 128))
        original.putpixel((31, 23), (250, 30, 40, 255))
        tags = PngImagePlugin.PngInfo()
        tags.add_text("Comment", "Sentetik")
        original.save(buffer, format="PNG", pnginfo=tags)
        provider = PngResize()
        source, params = {"image": buffer.getvalue()}, {"width": 16, "height": 12}
        outputs = provider.render(source, params)
        with Image.open(BytesIO(outputs["image.png"])) as picture:
            self.assertEqual(picture.size, (16, 12))
            self.assertEqual(picture.getpixel((3, 3))[3], 128)
            self.assertNotIn("Comment", picture.info)
        self.assertEqual(provider.verify(source, params, outputs)["width"], 16)
        with self.assertRaises(ValueError):
            provider.verify(source, params, {"image.png": source["image"]})
        with self.assertRaises(ValueError):
            provider.verify(source, params, {"image.png": outputs["image.png"] + b"trailing"})
        with self.assertRaises(ValueError):
            provider.render(source, {"width": True, "height": 12})


class AudioTests(unittest.TestCase):
    def assert_conversion(self, provider):
        source = {"audio": waveform(440)}
        output = provider.render(source, {})
        self.assertEqual(provider.verify(source, {}, output)["samples"], 16_000)
        with wave.open(BytesIO(output["audio.wav"]), "rb") as stream:
            self.assertEqual((stream.getnchannels(), stream.getsampwidth(), stream.getframerate()), (1, 2, 16_000))
            signal = struct.unpack("<16000h", stream.readframes(16000))
        middle = signal[4000:12000]
        self.assertIn(sum(a <= 0 < b for a, b in zip(middle, middle[1:])), (219, 220, 221))
        wrong = provider.render({"audio": waveform(600)}, {})
        with self.assertRaises(ValueError):
            provider.verify(source, {}, wrong)
        with self.assertRaises(ValueError):
            provider.render({"audio": waveform(440, rate=44_100)}, {})

    @unittest.skipUnless(find_spec("av"), "PyAV is optional")
    def test_pyav_wave(self):
        self.assert_conversion(PyAvWav())

    @unittest.skipUnless(Path(GST).is_file(), "GStreamer is optional")
    def test_gstreamer_wave(self):
        plugins = os.environ.get("HANDS_TEST_GST_PLUGINS")
        self.assert_conversion(GStreamerWav(plugin_dir=plugins) if plugins else GStreamerWav())


@unittest.skipUnless(find_spec("av") and find_spec("PIL"), "PyAV and Pillow are optional")
class VideoTests(unittest.TestCase):
    def test_numbered_mp4_frame_changes_pixels_and_is_verified(self):
        import av
        from PIL import Image
        buffer = BytesIO()
        with av.open(buffer, "w", format="mp4") as mp4:
            stream = mp4.add_stream("mpeg4", rate=2)
            stream.width, stream.height, stream.pix_fmt = 32, 24, "yuv420p"
            for color in ((240, 40, 10), (10, 40, 240), (10, 240, 40)):
                picture = Image.new("RGB", (32, 24), color)
                mp4.mux(stream.encode(av.VideoFrame.from_image(picture)))
            mp4.mux(stream.encode())
        video = {"video": buffer.getvalue()}
        provider = VideoFrame()
        first = provider.render(video, {"frame": 0})
        second = provider.render(video, {"frame": 1})
        self.assertEqual(provider.verify(video, {"frame": 1}, second)["timestamp_ms"], 500)
        with Image.open(BytesIO(second["image.png"])) as image:
            self.assertGreater(image.getpixel((10, 10))[2], 210)
        with self.assertRaises(ValueError):
            provider.verify(video, {"frame": 1}, first)
        with self.assertRaises(ValueError):
            provider.render(video, {"frame": 3})


if __name__ == "__main__":
    unittest.main()
