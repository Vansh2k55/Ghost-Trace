"""Optional encryption of stored data.

* The database is encrypted by SQLCipher with a random 256-bit key.
* Screenshots and the vector index are encrypted with AES-256-GCM.
* The key is stored beside the data, wrapped by Windows DPAPI, so only the same
  Windows account on the same computer can unwrap it.

This protects copied files and a stolen disk. It does not protect against
programs running as the signed-in user, which can ask DPAPI for the key.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

from storage.database import driver_for

log = logging.getLogger(__name__)

KEY_FILE = "key.bin"
PENDING_FILE = "encryption.pending"
DATABASE_FILE = "ghosttrace.db"
INDEX_FILE = "vectors.faiss"
_MAGIC = b"GTE1"
_NONCE_BYTES = 12
_SQLITE_HEADER = b"SQLite format 3\x00"


class EncryptionError(RuntimeError):
    pass


class FileCipher:
    """Encrypts whole files. Plain files are passed through when reading."""

    def __init__(self, key: bytes) -> None:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM

        self._aes = AESGCM(key)

    def encrypt(self, data: bytes) -> bytes:
        nonce = os.urandom(_NONCE_BYTES)
        return _MAGIC + nonce + self._aes.encrypt(nonce, data, _MAGIC)

    def decrypt(self, data: bytes) -> bytes:
        from cryptography.exceptions import InvalidTag

        if not is_encrypted(data):
            return data
        start = len(_MAGIC) + _NONCE_BYTES
        try:
            return self._aes.decrypt(data[len(_MAGIC) : start], data[start:], _MAGIC)
        except InvalidTag as error:
            raise EncryptionError("A stored file is damaged or uses another key") from error


def is_encrypted(data: bytes) -> bool:
    return data.startswith(_MAGIC)


def database_is_encrypted(path: Path) -> bool:
    """An existing, non-empty database without the SQLite header is encrypted."""
    try:
        with open(path, "rb") as handle:
            header = handle.read(len(_SQLITE_HEADER))
    except FileNotFoundError:
        return False
    return bool(header) and header != _SQLITE_HEADER


def load_key(data_dir: Path) -> bytes | None:
    import win32crypt

    path = Path(data_dir) / KEY_FILE
    if not path.exists():
        return None
    try:
        return win32crypt.CryptUnprotectData(path.read_bytes(), None, None, None, 0)[1]
    except Exception as error:  # pywintypes.error: another account or a damaged file
        raise EncryptionError(
            "The encryption key cannot be opened. Encrypted data can only be read by the "
            "Windows account that created it. Nothing has been deleted."
        ) from error


def create_key(data_dir: Path) -> bytes:
    """Return the existing key, or create and store a new one."""
    import win32crypt

    existing = load_key(data_dir)
    if existing is not None:
        return existing
    key = os.urandom(32)
    wrapped = win32crypt.CryptProtectData(key, "GhostTrace data key", None, None, None, 0)
    _replace(Path(data_dir) / KEY_FILE, wrapped)
    return key


def prepare(data_dir: Path, encrypt: bool) -> tuple[bytes | None, FileCipher | None]:
    """Bring stored data to the wanted state before it is opened.

    Returns the database key (None for a plain database) and the cipher used for
    files (None to write plain files). An interrupted conversion resumes here.
    """
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    database = data_dir / DATABASE_FILE
    pending = data_dir / PENDING_FILE
    encrypted = database_is_encrypted(database)
    if encrypted and load_key(data_dir) is None:
        raise EncryptionError(
            f"The database is encrypted but {KEY_FILE} is missing from {data_dir}. "
            "Nothing has been deleted."
        )
    exists = database.exists() and database.stat().st_size > 0
    if encrypt:
        key = create_key(data_dir)
        if exists and (not encrypted or pending.exists()):
            pending.touch()
            if not encrypted:
                _convert_database(database, None, key)
            _convert_files(data_dir, FileCipher(key), encrypt=True)
            log.info("Stored data is now encrypted")
        pending.unlink(missing_ok=True)
        return key, FileCipher(key)

    key = load_key(data_dir)
    if key is not None:
        pending.touch()
        if encrypted:
            _convert_database(database, key, None)
        _convert_files(data_dir, FileCipher(key), encrypt=False)
        # The key goes last: nothing encrypted may remain when it is removed.
        (data_dir / KEY_FILE).unlink()
        log.info("Stored data has been decrypted")
    pending.unlink(missing_ok=True)
    return None, None


def _convert_database(path: Path, old_key: bytes | None, new_key: bytes | None) -> None:
    """Copy the database under a different key, verify it, then swap it into place."""
    temporary = path.with_name(path.name + ".converting")
    temporary.unlink(missing_ok=True)
    driver = driver_for(b"")  # SQLCipher reads and writes both forms
    source = driver.connect(path, isolation_level=None)
    try:
        if old_key is not None:
            source.execute(f"PRAGMA key = \"x'{old_key.hex()}'\"")
        source.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        version = source.execute("PRAGMA user_version").fetchone()[0]
        expected = source.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        literal = f"\"x'{new_key.hex()}'\"" if new_key is not None else "''"
        source.execute(f"ATTACH DATABASE ? AS converted KEY {literal}", (str(temporary),))
        source.execute("SELECT sqlcipher_export('converted')")
        source.execute(f"PRAGMA converted.user_version = {int(version)}")
        source.execute("DETACH DATABASE converted")
    finally:
        source.close()

    check = driver.connect(temporary, isolation_level=None)
    try:
        if new_key is not None:
            check.execute(f"PRAGMA key = \"x'{new_key.hex()}'\"")
        # The export copies the full-text index tables in a form FTS5 rejects, so
        # the index is regenerated from the copied rows.
        check.execute("INSERT INTO memories_fts(memories_fts) VALUES('rebuild')")
        found = check.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
        healthy = check.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    finally:
        check.close()
    if found != expected or not healthy:
        temporary.unlink(missing_ok=True)
        raise EncryptionError("The converted database failed verification; nothing was changed")
    for suffix in ("-wal", "-shm"):
        path.with_name(path.name + suffix).unlink(missing_ok=True)
    os.replace(temporary, path)


def _convert_files(data_dir: Path, cipher: FileCipher, *, encrypt: bool) -> None:
    # The vector index is a cache and is rebuilt from the database.
    (data_dir / INDEX_FILE).unlink(missing_ok=True)
    for path in (data_dir / "screenshots").rglob("*.webp"):
        data = path.read_bytes()
        if is_encrypted(data) == encrypt:
            continue
        _replace(path, cipher.encrypt(data) if encrypt else cipher.decrypt(data))


def _replace(path: Path, data: bytes) -> None:
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(data)
    os.replace(temporary, path)
