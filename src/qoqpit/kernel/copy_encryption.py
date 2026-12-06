"""Protect secrets and native history before handing a copy to its destination."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import PurePosixPath
from secrets import token_bytes

from cryptography.exceptions import InvalidTag, UnsupportedAlgorithm
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.argon2 import Argon2id

from qoqpit.kernel.copy_destinations import MAX_COPY_FILE_BYTES, CopyError, CopyFile, CopySnapshot
from qoqpit.kernel.copy_files import private_file

DIRECTORY = PurePosixPath("private-copy-v1")
SALT = DIRECTORY / "salt"
SALT_BYTES = 16
NONCE_BYTES = 12
TAG_BYTES = 16


@dataclass
class CopyPassphrase:
    value: bytes | None = field(default=None, repr=False)
    prompt: Callable[[], bytes | None] | None = None

    def unlock(self) -> bytes | None:
        if self.value is None and self.prompt is not None:
            self.value = self.prompt()
        return self.value


def _cipher(passphrase: bytes, salt: bytes) -> AESGCM:
    try:
        key = Argon2id(salt=salt, length=32, iterations=3, lanes=1, memory_cost=64 * 1024)
        return AESGCM(key.derive(passphrase))
    except UnsupportedAlgorithm:
        raise CopyError(
            "Copy encryption is unavailable. Reinstall Qoqpit's dependencies."
        ) from None


def _context(installation: str, path: PurePosixPath) -> bytes:
    return f"qoqpit/{DIRECTORY}\0{installation}\0{path}".encode()


def protect(snapshot: CopySnapshot, passphrase: bytes) -> CopySnapshot:
    files = {path: file for path, file in snapshot.files.items() if not private_file(path)}
    omitted = set(snapshot.omitted)
    limit = MAX_COPY_FILE_BYTES - NONCE_BYTES - TAG_BYTES
    sensitive = {}
    for path, file in snapshot.files.items():
        if private_file(path):
            if len(file.content) > limit:
                omitted.add(path)
            else:
                sensitive[path] = file
    if sensitive:
        salt = token_bytes(SALT_BYTES)
        cipher = _cipher(passphrase, salt)
        files[SALT] = CopyFile(salt)
        for path, file in sensitive.items():
            nonce = token_bytes(NONCE_BYTES)
            encrypted = cipher.encrypt(nonce, file.content, _context(snapshot.installation, path))
            files[DIRECTORY / path] = CopyFile(nonce + encrypted)
    return replace(snapshot, files=files, omitted=tuple(sorted(omitted)))


def unprotect(
    snapshot: CopySnapshot, protected: Mapping[PurePosixPath, CopyFile], passphrase: CopyPassphrase
) -> dict[PurePosixPath, CopyFile] | None:
    """Return the authenticated private files, or None when restoring without them."""
    if not protected:
        return {}
    salt = protected.get(SALT)
    if salt is None or len(salt.content) != SALT_BYTES:
        raise CopyError("The encrypted copy header is invalid. Check the backup repository.")
    files = {path.relative_to(DIRECTORY): file for path, file in protected.items() if path != SALT}
    if not files or any(
        not private_file(path) or len(file.content) < NONCE_BYTES + TAG_BYTES
        for path, file in files.items()
    ):
        raise CopyError("The encrypted copy contains invalid files. Check the backup repository.")
    password = passphrase.unlock()
    if not password:
        return None
    cipher = _cipher(password, salt.content)
    try:
        return {
            path: CopyFile(
                cipher.decrypt(
                    file.content[:NONCE_BYTES],
                    file.content[NONCE_BYTES:],
                    _context(snapshot.installation, path),
                )
            )
            for path, file in files.items()
        }
    except InvalidTag:
        raise CopyError("The passphrase could not unlock the copy. Check it and retry.") from None
