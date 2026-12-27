"""The keys of AI apps. A key is shown once; the file holds its digest."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import math
import secrets
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal, get_args

from armlab import oscompat
from armlab.jobs import _file_lock

log = logging.getLogger(__name__)

Access = Literal["look", "act"]
MAX_KEYS = 20
PREFIX = "armlab_"


@dataclass(frozen=True)
class Key:
    id: str
    name: str
    access: Access
    created_at: float  # seconds since 1970
    pictures: bool = False


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode("utf-8", "replace")).hexdigest()


def is_time(value: Any) -> bool:
    """Seconds that JSON can carry: Python would also read NaN from a damaged file."""
    return isinstance(value, float) and math.isfinite(value)


def _key(row: Any) -> tuple[str, Key]:
    digest = row["sha256"]
    key = Key(row["id"], row["name"], row["access"], row["created_at"], row.get("pictures", False))
    texts = (digest, key.id, key.name)
    if not all(isinstance(text, str) for text in texts) or key.access not in get_args(Access):
        raise ValueError("not a key")
    if not isinstance(key.pictures, bool):
        raise ValueError("not a picture permission")
    if not is_time(key.created_at):
        raise ValueError("not a time")
    return digest, key


class KeyStore:
    """``find`` answers from memory, for the event loop. Everything else reads the file first,
    which another agent of this computer may have changed."""

    def __init__(self, file: Path) -> None:
        self.file = file
        self._changing = threading.Lock()  # what was read first must not be kept last
        self._keys: dict[str, Key] = {}
        with contextlib.suppress(OSError):  # what cannot be read opens nothing
            self._read()

    def find(self, secret: str) -> Key | None:
        return self._keys.get(_digest(secret))

    def list(self) -> list[Key]:
        with self._changing:
            self._read()
            return list(self._keys.values())

    def refresh(self) -> None:
        """For a key that ``find`` does not know: another agent may have made it."""
        with contextlib.suppress(OSError):
            self.list()

    def still_there(self, key: Key) -> bool:
        try:
            return key in self.list()
        except OSError as exc:
            log.warning("the keys of AI apps could not be read: %s", exc)
            return False

    def make(self, name: str, access: str, pictures: bool = False) -> tuple[Key, str]:
        """A new key and its secret, which cannot be read again."""
        name = name.strip()
        if not 1 <= len(name) <= 40 or not name.isprintable():
            raise ValueError("The name must have 1 to 40 characters on one line.")
        if access not in get_args(Access):
            raise ValueError("The permission must be look or act.")
        if not isinstance(pictures, bool):
            raise ValueError("The pictures permission must be true or false.")
        secret = PREFIX + secrets.token_urlsafe(32)
        key = Key(secrets.token_hex(6), name, access, time.time(), pictures)
        with self._changing, _file_lock(self.file.with_suffix(".lock")):
            damaged, keys = self._read(), self._keys
            if any(name.casefold() == other.name.casefold() for other in keys.values()):
                raise ValueError(f'There is already a key "{name}". Choose another name.')
            if len(keys) >= MAX_KEYS:
                raise ValueError(f"There can be {MAX_KEYS} keys. Delete one first.")
            if damaged:
                oscompat.replace(self.file, self.file.with_suffix(".json.broken"))
            self._write({**keys, _digest(secret): key})
        return key, secret

    def delete(self, key_id: str) -> bool:
        with self._changing, _file_lock(self.file.with_suffix(".lock")):
            self._read()
            left = {digest: key for digest, key in self._keys.items() if key.id != key_id}
            if len(left) == len(self._keys):
                return False
            self._write(left)
        return True

    def _read(self) -> bool:
        """Whether the file is damaged. An OSError goes to the caller: a file that cannot be read
        now may hold keys, and must not be replaced by one without them."""
        damaged = False
        try:
            text = self.file.read_bytes().decode("utf-8")
            keys = dict(_key(row) for row in json.loads(text)["keys"])
        except FileNotFoundError:
            keys = {}
        except (ValueError, TypeError, KeyError, RecursionError):
            log.warning("the file with the keys of AI apps is damaged: %s", self.file)
            keys, damaged = {}, True
        self._keys = keys
        return damaged

    def _write(self, keys: dict[str, Key]) -> None:
        rows = [{**asdict(key), "sha256": digest} for digest, key in keys.items()]
        oscompat.atomic_write_text(self.file, json.dumps({"keys": rows}, indent=1))
        self._keys = keys
