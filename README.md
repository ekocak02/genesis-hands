# GENESIS HANDS

HANDS is a local action library for agents. A trusted application chooses a workspace and providers. An agent proposes a change. HANDS previews it, checks the current inputs, performs the approved work and returns a receipt after reading back the result.

The Python core and JSON CLI work without a model, network service, Cortex or Senses. This checkout targets Linux with Python 3.11 or newer and a private local filesystem supporting renameat2. The host must control access to the workspace during a write.

## Try a local operation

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

Changes to originals and moves require a new host decision on the full diff. Enable `allow_originals` only within the authorized scope. Pass the reviewed digest through the trusted `--confirm` argument or Python `confirm` parameter. A digest identifies a plan. The trusted caller supplies authority. A different provider, policy or input revision requires a new preview.

## Verification and recovery

- Reserve one key per logical operation. Check status after a lost response. Reconcile uncertain effects before taking further action.
- A generated bundle is prepared inside the workspace and published under a fresh name. Failed verification must stop delivery. A local SQLite record cannot make a remote service transactional.
- Keep the private `.hands` directory with the workspace. It holds the journal and local recovery data, which can include earlier file contents. Respect the recovery quota. Archive deliberately when full.
- Inspect the recovery preview before approving it. A subsequent user edit can make an item ineligible. Check failed and unchanged counts even when some changes succeeded.
- Use a private workspace with cooperative writers. Independent programs editing the same paths can race filesystem operations. Prefer a new output bundle whenever exclusive access is unavailable.

## Optional capabilities

Install only the extras required by your host from a reviewed checkout. The base package has no mandatory third-party Python dependencies. Browser engines, desktop runtimes, guest images, fonts, and external command-line tools are provisioned separately by the host.

| Area | Entry point | Scope |
|---|---|---|
| Files | `genesis_hands.core.Engine` | Scoped writes, copy, rename, archive, status and recovery |
| Documents | `genesis_hands.office` | WORKBENCH template with independent text and rendered PDF checks using Poppler. The documents extra provides additional authoring libraries. |
| Data and media | [Providers](docs/media.md) | Order transformation, PNG, audio, video frames and timed subtitles. The media extra supplies PyAV and Pillow. |
| Web | [Drafts](docs/web.md) | Loopback fixture, API and optional Playwright browser. No live accounts. |
| Workshop | `genesis_hands.workshop` | Catalog, pinned providers, workflows and isolated candidate trials |
| Desktop | `genesis_hands.rooms` | Separate local graphical rooms, terminal, observation and control transfer |

A provider must be tested for the specific operation and document features. A successful template edit does not guarantee preservation of arbitrary office files. Use [the agent guide](SKILL.md) when integrating with an assistant.

## Development

```sh
python3 -m unittest discover -s tests -v
```

Review skipped tests separately. Optional desktop, browser and media checks require local runtimes. No examples require personal files or a signed-in profile.

[MIT license](LICENSE)
