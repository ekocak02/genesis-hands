"""Convert bounded local PCM WAV to canonical 16 kHz mono PCM16 WAV."""

from hashlib import file_digest, sha256
from io import BytesIO
import os
from pathlib import Path
import re
import subprocess
import wave

from ._contract import optional, parameters, payload, require


TARGET_RATE = 16_000
MAX_SECONDS = 30
_GST_MODULES = ("coreelements", "wavparse", "audioconvert", "audioresample")
_DEFAULT_PLUGINS = Path("/usr/lib/x86_64-linux-gnu/gstreamer-1.0")


def _read_wav(raw):
    try:
        with wave.open(BytesIO(raw), "rb") as stream:
            rate, channels, count = stream.getframerate(), stream.getnchannels(), stream.getnframes()
            require(rate in (16_000, 48_000) and channels in (1, 2) and stream.getsampwidth() == 2
                    and rate // 100 <= count <= rate * MAX_SECONDS, "Unsupported WAV rate, channels, width or duration")
            pcm = stream.readframes(count)
            require(len(pcm) == count * channels * 2, "Truncated WAV data")
    except (wave.Error, EOFError) as error:
        raise ValueError("Unreadable PCM WAV") from error
    return pcm, rate, channels


def _wav(pcm, rate, channels):
    target = BytesIO()
    with wave.open(target, "wb") as stream:
        stream.setparams((channels, 2, rate, 0, "NONE", "not compressed"))
        stream.writeframes(pcm)
    return target.getvalue()


class _WaveProvider:
    def _source(self, inputs, params):
        parameters(params)
        return _read_wav(payload(inputs, "audio"))

    def _converted(self, pcm, rate, channels):
        result = self._convert(_wav(pcm, rate, channels))
        expected_count = round(len(pcm) // (channels * 2) * TARGET_RATE / rate)
        require(len(result) % 2 == 0 and abs(len(result) // 2 - expected_count) <= 1, "Resampler returned the wrong duration")
        return result

    def render(self, inputs, params):
        pcm = self._converted(*self._source(inputs, params))
        return {"audio.wav": _wav(pcm, TARGET_RATE, 1)}

    def verify(self, inputs, params, outputs):
        expected = self._converted(*self._source(inputs, params))
        raw = payload(outputs, "audio.wav")
        pcm, rate, channels = _read_wav(raw)
        require(rate == TARGET_RATE and channels == 1 and pcm == expected
                and raw == _wav(pcm, rate, channels), "WAV samples, encoding or container metadata differ")
        return {"ok": True, "sample_rate": rate, "channels": channels, "sample_width_bytes": 2, "samples": len(pcm) // 2}


class PyAvWav(_WaveProvider):
    name = "pyav-wav-16k"

    def __init__(self):
        self._av = optional("av")
        version = ".".join(map(str, self._av.library_versions["libswresample"]))
        self.version = f"1+pyav.{self._av.__version__}+swresample.{version}"

    def _convert(self, wav):
        try:
            converter = self._av.AudioResampler(format="s16", layout="mono", rate=TARGET_RATE)
            output = bytearray()
            with self._av.open(BytesIO(wav), format="wav") as source:
                for frame in source.decode(audio=0):
                    for converted in converter.resample(frame):
                        output.extend(bytes(converted.planes[0])[:converted.samples * 2])
            for converted in converter.resample(None):
                output.extend(bytes(converted.planes[0])[:converted.samples * 2])
            return bytes(output)
        except (self._av.FFmpegError, OSError, OverflowError) as error:
            raise ValueError("PyAV could not resample the WAV") from error


def _sha(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").digest()


class GStreamerWav(_WaveProvider):
    name = "gstreamer-wav-16k"

    def __init__(self, *, executable="/usr/bin/gst-launch-1.0", plugin_dir=_DEFAULT_PLUGINS):
        require(Path(executable).is_absolute() and Path(plugin_dir).is_absolute(),
                "GStreamer runtime paths must be absolute")
        self._program = Path(executable)
        self._plugins = Path(plugin_dir)
        self._env = {"PATH": os.defpath, "LANG": "C.UTF-8", "HOME": "/", "XDG_CACHE_HOME": "/dev/null",
                     "GST_REGISTRY_1_0": "/dev/null", "GST_REGISTRY_FORK": "no",
                     "GST_PLUGIN_SYSTEM_PATH_1_0": str(self._plugins)}
        self._binary_fingerprint = self._fingerprint()
        version = re.search(rb"GStreamer ([0-9.]+)", self._invoke(("--version",), b""))
        require(version is not None, "Unknown GStreamer runtime")
        self._runtime_version = version[1].decode()

    def _fingerprint(self):
        try:
            fingerprint = sha256(_sha(self._program))
            for name in _GST_MODULES:
                fingerprint.update(_sha(self._plugins / f"libgst{name}.so"))
        except OSError as error:
            raise ValueError("The GStreamer executable or required modules are unavailable") from error
        return fingerprint.hexdigest()

    @property
    def version(self):
        return f"1+gstreamer.{self._runtime_version}+{self._fingerprint()}"

    def _invoke(self, arguments, data):
        try:
            process = subprocess.run([str(self._program), *arguments], input=data, env=self._env,
                                     capture_output=True, timeout=15, check=True)
        except (OSError, subprocess.SubprocessError) as error:
            raise ValueError("GStreamer could not complete the local WAV operation") from error
        return process.stdout

    def _convert(self, wav):
        require(self._fingerprint() == self._binary_fingerprint, "GStreamer runtime changed since provider selection")
        return self._invoke(("-q", "fdsrc", "fd=0", "!", "wavparse", "!", "audioconvert", "dithering=none",
                             "noise-shaping=none", "!", "audioresample", "!",
                             "audio/x-raw,format=S16LE,channels=1,rate=16000", "!", "fdsink", "fd=1"), wav)
