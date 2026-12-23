# GENESIS HANDS

HANDS is a local action library for agents. A trusted application chooses a workspace and providers. An agent proposes a change. HANDS previews it, checks the current inputs, performs the approved work and returns a receipt after reading back the result.

The Python core and JSON CLI work without a model, network service, Cortex or Senses. This checkout targets Linux with Python 3.11 or newer and a private local filesystem supporting renameat2. The host must control access to the workspace during a write.

## Try a local operation

Use this checkout directly or install a reviewed wheel in your own virtual environment. The wheel contains the library, CLI, agent guide and Workshop demo. Other examples below use the source checkout. Use a fresh directory and Python with `venv` and `ensurepip` available.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --no-index /path/to/genesis_hands-0.1.1-py3-none-any.whl
.venv/bin/genesis-hands catalog </dev/null
```

If your Python distribution omits `ensurepip` and you have uv, use this offline route with a local Python executable.

```sh
uv venv --offline --python /usr/bin/python3 .venv
uv pip install --offline --no-deps --python .venv/bin/python /path/to/genesis_hands-0.1.1-py3-none-any.whl
.venv/bin/genesis-hands catalog </dev/null
```

From this checkout, list the provider catalog. Discovery alone grants no permission.

```sh
python3 -m genesis_hands catalog </dev/null
```

This example grants permission to create a new file in a temporary workspace. A second application of the same plan returns the existing result.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
from genesis_hands.core import Engine

with TemporaryDirectory() as directory:
    root = Path(directory)
    engine = Engine(root, allow_new=True)
    plan = engine.preview({
        "key": "report-001",
        "operations": [{"op": "write", "path": "report.txt", "text": "Checked\n"}],
    })
    assert not (root / "report.txt").exists()
    receipt = engine.apply(plan)
    assert receipt["status"] == "completed"
    assert engine.apply(plan) == receipt
    assert (root / "report.txt").read_text() == "Checked\n"
    print(receipt)
```

## Host integration

A host calling the CLI supplies an absolute policy file with an existing workspace. Keep the file outside the workspace and restrict access to the host. A minimal example follows.

```json
{"root":"/absolute/private/workspace","allow_new":true,"allow_originals":false,"providers":[]}
```

| Command | JSON on standard input | Output |
|---|---|---|
| catalog | Optional capability filter | Provider metadata |
| preview | Operation request | Revision-bound plan |
| apply | Complete plan | Receipt or refusal |
| status | Operation key object | Stored state |
| preview-undo | Operation key object | Recovery plan |
| candidate-test | Synthetic fixtures | Isolated test result |

The host supplies `--host-config` for workspace operations. Restrict an agent to request data. Giving it arbitrary command-line arguments, policy files or unmediated shell access lets it act with the host's authority. The plan contains input values and may contain private data. Keep it out of logs.

Requests and host policy files are limited to 2 MiB each. The CLI accepts up to 8 MiB for serialized plans on `apply`. Both preview commands check the encoded plan size and return `plan_too_large` if needed. Split large requests into smaller batches with distinct operation keys.

For a first CLI round trip, run these commands from the checkout. The example leaves a new temporary directory for inspection. It only grants new-file creation inside that directory's workspace.

```sh
demo=$(mktemp -d)
mkdir "$demo/work"
printf '{"root":"%s/work","allow_new":true,"providers":[]}\n' "$demo" > "$demo/host.json"
printf '%s\n' '{"key":"sample-1","operations":[{"op":"write","path":"hello.txt","text":"Hello"}]}' |
  python3 -m genesis_hands preview --host-config "$demo/host.json" > "$demo/plan.json"
python3 -m genesis_hands apply --host-config "$demo/host.json" < "$demo/plan.json"
printf '%s\n' '{"key":"sample-1"}' | python3 -m genesis_hands status --host-config "$demo/host.json"
cat "$demo/work/hello.txt"
```

Changes to originals and moves require a new host decision on the full diff. Enable `allow_originals` only within the authorized scope. Pass the reviewed digest through the trusted `--confirm` argument or Python `confirm` parameter. A digest identifies a plan. The trusted caller supplies authority. A different provider, policy or input revision requires a new preview.

## Verification and recovery

- Reserve one key per logical operation. Check status after a lost response. Reconcile uncertain effects before taking further action.
- A generated bundle is checked before publication and reread afterwards. If the second check fails, the directory may already be visible. Only release it to consumers after a verified completion receipt. Inspect unresolved outputs before recovery. A local SQLite record cannot make a remote service transactional.
- Add `.genesis/` and `.hands/` to the `.gitignore` of a project before publishing it. GENESIS tools may keep private project records there.
- Keep the private `.hands` directory with the workspace. It holds the journal and local recovery data, which can include earlier file contents. Respect the recovery quota. Archive deliberately when full.
- A repeated undo returns the recorded outcome with `verification.historical=true` and `verification.read_after_write=false`. Check current paths separately if you need their present contents.
- Inspect the recovery preview before approving it. A subsequent user edit can make an item ineligible. Check failed and unchanged counts even when some changes succeeded.
- Use a private workspace with cooperative writers. Independent programs editing the same paths can race filesystem operations. Prefer a new output bundle whenever exclusive access is unavailable.

## Optional capabilities

Install only the extras required by your host from a reviewed checkout. The base package has no mandatory third-party Python dependencies. Browser engines, desktop runtimes, guest images, fonts, and external command-line tools are provisioned separately by the host.

| Area | Entry point | Scope |
|---|---|---|
| Files | [Engine](docs/core.md) and [folder organizer](docs/organize.md) | Scoped writes, copy, rename, archive, status and recovery |
| Documents | [Office](docs/office.md) and [Glassbox to WORKBENCH](docs/glassbox.md) | Reviewed template with independent text and rendered PDF checks using Poppler. The documents extra enables multi-item quotations. |
| Free-form documents | [Agent skill](genesis_hands/skill_documents/SKILL.md) and [example](examples/documents.py) | Short instructions for writing and checking Word, PDF and Excel files with the libraries in the documents extra |
| Data and media | [Providers](docs/media.md) | Order transformation, PNG, audio, video frames and timed subtitles. The media extra supplies PyAV and Pillow. |
| Web | [Drafts](docs/web.md) | Loopback fixture, API and optional Playwright browser. No live accounts. |
| Workshop | [Workshop](docs/workshop.md) | Catalog, pinned providers, workflows and isolated candidate trials |
| Desktop | [Local rooms](docs/rooms.md) and [minimal VM](docs/minivm.md) | Separate graphical sessions, terminals, observation and control transfer |

A provider must be tested for the specific operation and document features. A successful template edit does not guarantee preservation of arbitrary office files. Use [the agent guide](SKILL.md) when integrating with an assistant.

## Optional desktops

The HANDS core requires neither Bubblewrap (`bwrap`) nor KVM. [Workshop candidate tests and execution](docs/workshop.md#test-and-approve-a-new-candidate) require Bubblewrap and a system Python even when no desktop is running.

[Local rooms](docs/rooms.md) use Bubblewrap and separate Xvfb displays on the host kernel. In the viewer, a person controls room A while room B stays in observation mode.

![Two local rooms showing a text editor and a draft form, each with its own terminal](docs/images/bwrap-rooms.png)

[Minimal KVM rooms](docs/minivm.md) run a QEMU guest using host-supplied boot media and access to `/dev/kvm`. The guest editor shows two lines of sample text.

![Guest desktop with a.txt open in a text editor](docs/images/kvm-editor.png)

## Development

```sh
python3 -m unittest discover -s tests -v
```

To check the fixed [WORKBENCH v2](docs/office.md) profile from the checkout,
use Linux, Python 3.11+, local renameat2 support, and executable Poppler
tools `/usr/bin/pdftotext` and `/usr/bin/pdftoppm`.

```sh
python3 -B -m examples.check_workbench
```

The gate requires every [listed case](tests/workbench_required.txt) and all
new tests in the same module to pass. A skip or expected failure blocks it.
The result covers the synthetic workbook and PDF checks only. Validate
`office.offer` and [Glassbox](docs/glassbox.md) separately.

The MiniVM monitor test needs permission to bind and connect local UNIX
sockets. Command tests build arguments with temporary files and never boot
a VM. Workshop needs permission to create isolated namespaces with Bubblewrap
and run the system Python inside them. A denied capability fails the relevant
integration test. A successful Office check says nothing about host VM or
sandbox readiness.

Review skipped tests separately. Optional desktop, browser and media checks require local runtimes. No examples require personal files or a signed-in profile.

### Continuous integration

The [GitHub Actions workflow](.github/workflows/check.yml) runs on pushes, pull requests and manual dispatches. Its full-profile Ubuntu 24.04 / Python 3.12 job requires all 113 synthetic test cases to pass with zero skips and runs the independent WORKBENCH gate. It provisions Poppler, GStreamer, PyAV, Pillow, the document extras, Chromium, Xvfb/TWM and Bubblewrap. It builds Senses and Cortex from pinned commits and uses the synthetic Glassbox fixtures from a pinned Guardian commit.

The full suite runs with read-only checkout and fixture mounts, temporary writable storage and a private loopback network. A namespace or runtime failure fails the job. MiniVM tests exercise command construction and local monitor sockets without booting a VM. Independent Python 3.11 and 3.13 jobs use uv 0.12.19 to verify the base package offline without the optional runtime profile.

The [benchmark](benchmarks/README.md) compares direct execution and HANDS with the same verification workload. When isolating Poppler on Linux, expose the matching system font cache read-only alongside the system fonts and configuration. A missing cache can lead to repeated font scans in every rendering process.

[MIT license](LICENSE)
