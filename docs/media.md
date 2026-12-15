# Local data and media providers

A host registers the providers it trusts and selects one in an action request. Providers accept byte inputs and JSON parameters. The engine owns paths, preview, approval, publication and recovery. A changed provider name or version invalidates a prior preview.

| Provider class | Request name | Input role | Parameters | Output |
| --- | --- | --- | --- | --- |
| `CsvOrders` | `csv-orders` | `orders` | `delimiter`, `status` | `table.csv` |
| `SqliteOrders` | `sqlite-orders` | `orders` | Same as CSV | `table.csv` |
| `PngResize` | `pillow-png-resize` | `image` | `width`, `height` | `image.png` |
| `PyAvWav` | `pyav-wav-16k` | `audio` | Empty object | `audio.wav` |
| `GStreamerWav` | `gstreamer-wav-16k` | `audio` | Empty object | `audio.wav` |
| `SrtToWebVtt` | `srt-webvtt` | `subtitles` | `offset_ms`, default 0 | `subtitles.vtt` |
| `VideoFrame` | `pyav-video-frame` | `video` | `frame`, zero-based index 0–119 | `image.png` |

Import the classes from `genesis_hands.media`. CSV, SQLite and subtitles use the standard library. SQLite requires 3.37 or later. Image and video frame operations need Pillow. PyAV handles audio and video formats. GStreamer requires a host-installed executable and the `coreelements`, `wavparse`, `audioconvert`, and `audioresample` modules. The host may provide absolute GStreamer runtime paths at construction. The provider fingerprints the executable and selected modules. [Pillow](https://pillow.readthedocs.io/en/stable/about.html#license) · [PyAV](https://github.com/PyAV-Org/PyAV) · [FFmpeg licensing](https://ffmpeg.org/legal.html) · [GStreamer licensing](https://gstreamer.freedesktop.org/documentation/frequently-asked-questions/licensing.html)

```python
from genesis_hands.core import Engine
from genesis_hands.media import CsvOrders, SqliteOrders

providers = (CsvOrders(), SqliteOrders())
engine = Engine(workspace, providers=providers, allow_new=True)
plan = engine.preview({
    "key": "order-export",
    "provider": "csv-orders",
    "inputs": {"orders": "incoming.csv"},
    "params": {"delimiter": ";", "status": "onaylı"},
    "target": "converted",
})
receipt = engine.apply(plan)
```

Run the self-contained synthetic example from the checkout with `python -m examples.media_pipeline`. The same request can select SQLite with a fresh preview. Both paths retain row order, leading-zero identifiers, Turkish text, empty strings and the reserved `\N` NULL marker. The input header is `sku;şehir;fiyat;adet;durum;not`, with the chosen separator. Prices use two fractional digits and a decimal comma. Output prices and totals use integer cents. The output verifier checks the entire table and returns row and total counts.

PNG supports single frames with a 2,048-pixel edge and a 2,097,152-pixel image budget. The resize returns RGBA, removes source metadata and verifies all decoded channels. Orientation and color profiles do not affect the resize. WAV input is PCM16 at 16 or 48 kHz, one or two channels, from 10 ms to 30 seconds. Both audio providers produce mono PCM16 at 16 kHz. The two resamplers can produce different valid waveforms. Each verifier checks the decoded samples and canonical container against its selected provider. MP4 frame extraction supports one H.264 or MPEG-4 video stream. It verifies the full decoded frame and reports its presentation timestamp. It does not transcode video.

The subtitle provider accepts UTF-8 plain SubRip, preserves multiline Turkish cue text and emits escaped UTF-8 WebVTT. Cue starts must be nondecreasing. The offset must leave all cues in the first 24 hours. Styled cues require a separate capability. Senses can independently reread published table values, audio tracks, PNG pixels and sidecar cue intervals. [WebVTT](https://www.w3.org/TR/webvtt/)
