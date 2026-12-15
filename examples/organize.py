"""Synthetic folder organization and approved undo. Run with python -m examples.organize."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from genesis_hands.core import Engine
from genesis_hands.organize import Organizer


def demo(root):
    inbox = root / "inbox"
    inbox.mkdir()
    expected = {}
    for i in range(2000):
        if i < 200:
            name = f"Meeting Minutes {i}.TXT"
        elif i < 202:
            name = ("Product image.JPG", "Product_image.JPG")[i - 200]
        else:
            name = f"tables--budget-{i}.csv"
        content = f"fixture {0 if i == 1 else i}"
        (inbox / name).write_text(content)
        expected[name] = content

    host = Engine(root, allow_originals=True)
    organizer = Organizer(host)
    proposal = organizer.preview("inbox", key="review-1")
    collisions = [x for x in proposal["skipped"] if x["reason"] == "collision"]
    if (proposal["discovered"], len(proposal["moves"]), len(collisions), len(proposal["duplicates"])) != (
            2000, 200, 2, 1):
        raise RuntimeError("Unexpected inventory")

    # Only the host of this temporary fixture grants these two approvals.
    receipt = organizer.apply(proposal, confirm=proposal["approval"])
    if receipt != organizer.apply(proposal, confirm=proposal["approval"]):
        raise RuntimeError("Replay changed the receipt")
    edited = inbox / "documents--meeting-minutes-0.txt"
    edited.write_text("later user edit")
    undo = host.preview_undo("review-1")
    restored = host.apply(undo, confirm=undo["approval"])
    del expected["Meeting Minutes 0.TXT"]
    expected[edited.name] = "later user edit"
    if expected != {p.name: p.read_text() for p in inbox.iterdir()}:
        raise RuntimeError("Unexpected final state")
    return dict(discovered=proposal["discovered"], duplicate_groups=len(proposal["duplicates"]),
                collisions=len(collisions), renamed=receipt["changes"]["applied"],
                restored=restored["changes"]["applied"], preserved_edits=restored["changes"]["failed"],
                status=restored["status"], checked=len(expected))


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        print(json.dumps(demo(Path(tmp)), indent=2))
