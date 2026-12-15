"""Translate plain UTF-8 SubRip cues into a deterministic WebVTT sidecar."""

from html import escape
import re

from ._contract import parameters, payload, require


_CLOCK = re.compile(r"([0-9]{2}):([0-5][0-9]):([0-5][0-9]),([0-9]{3})")
_DAY = 24 * 60 * 60 * 1000
_MAX_CUES = 10_000


def _ms(clock):
    match = _CLOCK.fullmatch(clock)
    require(match is not None, "Invalid SRT timestamp")
    hour, minute, second, fraction = map(int, match.groups())
    return ((hour * 60 + minute) * 60 + second) * 1000 + fraction


def _format(clock):
    seconds, ms = divmod(clock, 1000)
    minutes, second = divmod(seconds, 60)
    hours, minute = divmod(minutes, 60)
    return f"{hours:02d}:{minute:02d}:{second:02d}.{ms:03d}"


def _translate(raw, params):
    parameters(params, ("offset_ms",))
    offset = params.get("offset_ms", 0)
    require(type(offset) is int and -_DAY < offset < _DAY, "Invalid subtitle offset")
    try:
        text = raw.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    except UnicodeError as error:
        raise ValueError("SRT must be UTF-8") from error
    blocks = re.split(r"\n[ \t]*\n", text)
    require(0 < len(blocks) <= _MAX_CUES, "Subtitle cue budget exceeded")
    lines = ["WEBVTT", ""]
    previous_start = 0
    for block in blocks:
        match = re.fullmatch(r"([0-9]+)\n([^\n]+)\n([^\x00]+)", block, flags=re.DOTALL)
        require(match is not None, "Invalid SRT cue")
        _, span, cue = match.groups()
        ends = span.split(" --> ")
        require(len(ends) == 2 and cue.strip() and "<" not in cue and ">" not in cue
                and all(char.isprintable() or char in "\n\t" for char in cue), "Unsupported SRT cue text or timing")
        start, end = (_ms(clock) + offset for clock in ends)
        require(previous_start <= start < end <= _DAY, "Out-of-order or out-of-range cue")
        lines.extend((f"{_format(start)} --> {_format(end)}", escape(cue, quote=False), ""))
        previous_start = start
    return ("\n".join(lines) + "\n").encode(), len(blocks)


class SrtToWebVtt:
    name = "srt-webvtt"
    version = "1"

    def render(self, inputs, params):
        result, _ = _translate(payload(inputs, "subtitles"), params)
        payload({"subtitles.vtt": result}, "subtitles.vtt")
        return {"subtitles.vtt": result}

    def verify(self, inputs, params, outputs):
        expected, count = _translate(payload(inputs, "subtitles"), params)
        require(payload(outputs, "subtitles.vtt") == expected, "WebVTT text, cue order or interval differs")
        return {"ok": True, "cues": count}
