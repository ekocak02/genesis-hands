"""Bounded local PNG resizing and MP4 frame extraction."""

from io import BytesIO
import math

from ._contract import optional, parameters, payload, require


MAX_EDGE = 2048
MAX_PIXELS = 2_097_152


def _size(width, height):
    require(type(width) is int and type(height) is int and 0 < width <= MAX_EDGE
            and 0 < height <= MAX_EDGE and width * height <= MAX_PIXELS, "Image dimensions exceed the budget")
    return width, height


def _read_png(image, raw, *, clean=False):
    try:
        with image.open(BytesIO(raw), formats=("PNG",)) as png:
            _size(*png.size)
            require(getattr(png, "n_frames", 1) == 1 and png.mode in ("RGB", "RGBA", "L", "LA", "P"),
                    "Expected a supported still PNG")
            if clean:
                require(png.mode == "RGBA" and not png.info, "Output PNG metadata or pixel format differs")
            return png.convert("RGBA")
    except (OSError, SyntaxError, image.DecompressionBombError) as error:
        raise ValueError("Unreadable PNG") from error


def _encode_png(picture):
    picture.info.clear()
    output = BytesIO()
    picture.save(output, format="PNG")
    raw = output.getvalue()
    payload({"image.png": raw}, "image.png")
    return {"image.png": raw}


def _verify_png(image, outputs, expected):
    raw = payload(outputs, "image.png")
    decoded = _read_png(image, raw, clean=True)
    require(decoded.size == expected.size and decoded.tobytes() == expected.tobytes()
            and _encode_png(decoded)["image.png"] == raw,
            "Image pixels, alpha or dimensions differ")
    return {"ok": True, "width": decoded.width, "height": decoded.height}


class PngResize:
    name = "pillow-png-resize"

    def __init__(self):
        self._image = optional("PIL.Image")
        self.version = f"1+pillow.{self._image.__version__}"

    def _resize(self, inputs, params):
        parameters(params, ("width", "height"))
        wanted = _size(params.get("width"), params.get("height"))
        picture = _read_png(self._image, payload(inputs, "image"))
        return picture.resize(wanted, self._image.Resampling.LANCZOS)

    def render(self, inputs, params):
        return _encode_png(self._resize(inputs, params))

    def verify(self, inputs, params, outputs):
        return _verify_png(self._image, outputs, self._resize(inputs, params))


def _deny_nested_io(*_):
    raise OSError("Nested media I/O was denied")


class VideoFrame:
    name = "pyav-video-frame"

    def __init__(self):
        self._image = optional("PIL.Image")
        self._av = optional("av")
        codec = ".".join(map(str, self._av.library_versions["libavcodec"]))
        self.version = f"1+pyav.{self._av.__version__}+avcodec.{codec}+pillow.{self._image.__version__}"

    def _frame(self, inputs, params):
        parameters(params, ("frame",))
        wanted = params.get("frame")
        require(type(wanted) is int and 0 <= wanted < 120, "Frame index must be between 0 and 119")
        raw = payload(inputs, "video")
        try:
            with self._av.open(BytesIO(raw), format="mov", options={
                "protocol_whitelist": "pipe", "enable_drefs": "0", "use_absolute_path": "0",
                "probesize": "1048576", "analyzeduration": "2000000",
            }, io_open=_deny_nested_io) as container:
                require(len(container.streams.video) == 1, "Expected exactly one MP4 video stream")
                stream = container.streams.video[0]
                require(stream.codec_context.name in ("h264", "mpeg4"), "Unsupported MP4 video codec")
                _size(stream.width, stream.height)
                for index, frame in enumerate(container.decode(stream)):
                    if index != wanted:
                        continue
                    _size(frame.width, frame.height)
                    require(frame.pts is not None and frame.time_base is not None, "Frame has no presentation timestamp")
                    timestamp_ms = (frame.pts - (stream.start_time or 0)) * frame.time_base * 1000
                    require(math.isfinite(timestamp_ms) and 0 <= timestamp_ms <= 120_000, "Frame timestamp exceeds bounds")
                    return frame.to_image().convert("RGBA"), round(timestamp_ms)
        except (self._av.FFmpegError, OSError, OverflowError) as error:
            raise ValueError("Unreadable MP4 video") from error
        raise ValueError("Requested frame is beyond the end of the video")

    def render(self, inputs, params):
        image, _ = self._frame(inputs, params)
        return _encode_png(image)

    def verify(self, inputs, params, outputs):
        image, stamp = self._frame(inputs, params)
        return _verify_png(self._image, outputs, image) | {"frame": params["frame"], "timestamp_ms": stamp}
