"""Shared helpers for the small JSON files next to config.yaml.

Every store (groups, buses, program, Steuerung keys, ...) used to write its
file in place and to fall back to defaults when it could not parse it. A crash
or power cut mid-write therefore silently wiped the user's data on the next
start. These helpers write atomically (temp file + os.replace) and keep an
unreadable file as ``<name>.corrupt`` before anything overwrites it.

Making a file safe against a power cut (fsync) waits for the disk, which can
take long while OBS records. On the event loop that would hold up every page
and the mixer link, so what is saved during a service does not wait there:

- ``write_json_behind``: for state the service notes by itself (light levels,
  when a row started). Returns at once; one thread writes the newest version.
- ``write_json_async``: for what a user saves. The caller waits for the disk
  (and gets its error), the event loop does not.

Writes to one file never overtake each other, whichever way they came.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from . import pools

log = logging.getLogger("mixer.jsonstore")

_MISSING = object()


class CorruptJSONError(ValueError):
    """The file exists but does not contain valid JSON of the expected type."""


def read_json(path: Path, expected_type: type, default: Any = _MISSING) -> Any:
    """Return the parsed contents of ``path``.

    A missing file returns ``default`` (or raises FileNotFoundError when no
    default is given). An unreadable file is copied to ``<name>.corrupt``,
    logged, and then treated like a missing one, so the caller can start from
    defaults without losing the broken file for good.
    """
    if path in _behind:
        flush_writes(path)   # what was saved last, not the version before it
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        if default is _MISSING:
            raise
        return default
    try:
        if not text.strip():
            # Our writer always writes at least "{}" or "[]": an empty file is a
            # crash mid-write or a damaged disk, not "no data".
            raise CorruptJSONError("empty file")
        data = json.loads(text)
        if not isinstance(data, expected_type):
            raise CorruptJSONError(
                f"expected {expected_type.__name__}, got {type(data).__name__}"
            )
        return data
    except (ValueError, TypeError) as exc:
        try:
            backup = backup_corrupt(path)
            log.error("Unreadable %s (%s); kept a copy as %s", path, exc, backup)
        except OSError as copy_exc:
            log.error("Unreadable %s (%s); backup failed: %s", path, exc, copy_exc)
        if default is _MISSING:
            raise CorruptJSONError(str(exc)) from exc
        return default


def backup_corrupt(path: Path) -> Path:
    """Copy a broken file to ``<name>.corrupt`` and return the copy's path.

    An existing copy with other contents is never overwritten (a timestamped
    name is used instead), so the first broken version stays available.
    """
    backup = path.with_name(path.name + ".corrupt")
    if backup.exists() and backup.read_bytes() != path.read_bytes():
        backup = path.with_name(f"{path.name}.corrupt-{time.strftime('%Y%m%d-%H%M%S')}")
    shutil.copyfile(path, backup)
    return backup


# Order of writes: every write takes the next number when it is asked for, and
# one that is older than what is in the file already is dropped.
_order_lock = threading.Lock()
_asked: Dict[Path, int] = {}           # path -> number of its newest write
_written: Dict[Path, int] = {}         # path -> number of the write in the file
_path_locks: Dict[Path, threading.Lock] = {}
_behind: Dict[Path, Any] = {}          # path -> future of its newest background write


def _ask(path: Path) -> int:
    with _order_lock:
        _asked[path] = number = _asked.get(path, 0) + 1
        return number


def _dumps(data: Any, dumps_kwargs: dict) -> str:
    dumps_kwargs.setdefault("indent", 2)
    return json.dumps(data, **dumps_kwargs)


def _write(path: Path, text: str, number: int, only_newest: bool = False) -> None:
    with _order_lock:
        lock = _path_locks.setdefault(path, threading.Lock())
    with lock:
        with _order_lock:
            if number < _written.get(path, 0) or (only_newest and number < _asked[path]):
                return   # a newer version is in the file, or about to be
        tmp = path.with_name(path.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
        with _order_lock:
            _written[path] = number


def write_json_atomic(path: Path, data: Any, **dumps_kwargs: Any) -> None:
    """Write ``data`` as JSON so a crash leaves either the old or the new file."""
    text = _dumps(data, dumps_kwargs)
    path.parent.mkdir(parents=True, exist_ok=True)
    _write(path, text, _ask(path))


async def write_json_async(path: Path, data: Any, **dumps_kwargs: Any) -> None:
    """write_json_atomic without holding up the event loop: ``data`` is taken
    as it is now, the disk is waited for in a thread. Raises its error."""
    text = _dumps(data, dumps_kwargs)
    path.parent.mkdir(parents=True, exist_ok=True)
    await pools.run("disk", _write, path, text, _ask(path))


def write_json_behind(path: Path, data: Any, what: str = "", on_error: Optional[Callable[[], None]] = None,
                      **dumps_kwargs: Any) -> None:
    """Save ``data`` as it is now in the background. Of several versions in
    quick succession (a slider) only the newest needs to reach the disk. An
    error is logged, and ``on_error`` called (in the writing thread): nothing
    waits for this write."""
    text, number = _dumps(data, dumps_kwargs), _ask(path)

    def write() -> None:
        try:
            _write(path, text, number, only_newest=True)
        except OSError as exc:
            log.warning("Could not save %s to %s: %s", what or path.name, path, exc)
            if on_error is not None:
                on_error()

    future = pools.pool("disk").submit(write)
    with _order_lock:
        _behind[path] = future


def flush_writes(path: Optional[Path] = None, timeout: float = 10.0) -> None:
    """Wait for the background writes (of one file, or all: at shutdown)."""
    with _order_lock:
        futures = [f for p, f in _behind.items() if path is None or p == path]
    deadline = time.monotonic() + timeout
    for future in futures:
        try:
            future.result(max(0.0, deadline - time.monotonic()))
        except Exception as exc:  # noqa: BLE001 - shutdown goes on
            log.warning("A background write did not finish: %r", exc)
