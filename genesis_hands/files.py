"""Journal-free file primitives for a trusted, host-authorized Linux workspace.

The identity is [device, inode, size, mtime_ns, ctime_ns, mode]; read adds
the SHA-256 digest. Parent identities contain device and inode. same_move
compares identities across a rename, which changes ctime.

move uses a guarded, same-filesystem rename (no replacement by default)
or an atomic exchange (swap=True). A caller can reverse an exchange with
the same operation and the freshly observed identities of both files.
The caller owns authorization, intent recording, verification and cleanup.
Refusals raise HandsError; filesystem errors propagate as OSError.
"""

from .core._local import (
    digest,
    exists,
    identity,
    move,
    parent_id,
    read,
    relative,
    same_move,
)

__all__ = ["digest", "exists", "identity", "move", "parent_id", "read", "relative", "same_move"]
