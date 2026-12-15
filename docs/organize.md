# Organize a folder

Use `python -m examples.organize` from the checkout to run a disposable, synthetic example. It discovers 2,000 files, proposes safe renames, reports collisions, repeats the approved request, simulates a user edit and checks the whole directory after undo.

## Inspect before changing anything

Use a private workspace that you control. Save the plan outside the folder being reviewed. The command receives its authorized root from the host.

```sh
python -m genesis_hands.organize preview --root "$WORKSPACE" --folder inbox --key sort-01 > plan.json
```

Read `moves`, `duplicates`, `skipped` and the embedded engine plan. Only proceed after approving those exact changes. Supply the reviewed digest through a trusted channel.

```sh
python -m genesis_hands.organize apply --root "$WORKSPACE" --confirm "$APPROVED_DIGEST" < plan.json
```

To reverse the renames, review a new preview and its conflict list before confirming.

```sh
python -m genesis_hands.organize preview-undo --root "$WORKSPACE" --key sort-01 > undo.json
python -m genesis_hands.organize undo --root "$WORKSPACE" --confirm "$UNDO_DIGEST" < undo.json
```

The CLI is an operator tool. A caller that can select its own root and provide the confirmation can authorize changes. Give untrusted agents only a host-mediated proposal interface.

## Naming and scope

The organizer reads one relative subfolder. It groups regular files by SHA-256 and preserves every copy. The extension selects a category, without making claims about the contents. The stem uses Unicode NFKC, case folding and hyphen separators. For example, `Meeting Notes.TXT` becomes `documents--meeting-notes.txt`. Unknown extensions use `other`. Hidden names, directories, links, irregular files and unsafe or excessively long names are skipped. Competing names and existing destinations are reported and left alone, including case-folded collisions.

Add `--by-type` to move into existing child directories such as `documents/`, `tables/`, `images/`, `audio/`, `video/`, `archives/` and `other/`. A missing category is skipped. No directories are created during preview.

A preview without moves has no approval. For the first application the organizer rescans the folder. A changed inventory requires a fresh review. For recovery, reuse the original preview. The engine checks the bound action and recorded file identities instead of planning new moves from a partially organized folder.

## Python

```python
from genesis_hands.core import Engine
from genesis_hands.organize import Organizer

engine = Engine(workspace, allow_originals=True)
organizer = Organizer(engine)
proposal = organizer.preview("inbox", key="sort-01")
# The trusted host reviews this exact proposal and supplies approved_digest.
receipt = organizer.apply(proposal, confirm=approved_digest)
```

The [core recovery and concurrency limits](core.md) apply. Do not edit the same folder while the operation is executing.
