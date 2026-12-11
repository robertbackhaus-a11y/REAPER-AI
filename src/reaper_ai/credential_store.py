# Copyright (c) 2026 Robert Backhaus

"""Provider API keys in the operating system's credential store (Windows Credential Manager).

REAPER-AI keeps no key file and does no cryptography of its own: on Windows a key is a
generic credential of the current user (``CredWriteW``/``CredReadW``/``CredDeleteW`` from
``advapi32``, persisted per user on this machine). Other platforms have no store here;
they keep using the official environment variables, and saving a key is refused instead
of falling back to insecure storage.

Target names are ``<prefix>/<variable>``, for example ``REAPER-AI/ANTHROPIC_API_KEY``. The
prefix ``REAPER_CREDENTIAL_TARGET`` (default ``REAPER-AI``) lets a test or a second instance
use its own entries without touching the user's keys.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import uuid

STORE_NAME = "Windows Credential Manager"
# CRED_MAX_CREDENTIAL_BLOB_SIZE is 5 * 512 bytes; keys are stored as UTF-16-LE.
MAX_SECRET_CHARS = 1_000
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168


class CredentialStoreError(RuntimeError):
    """The credential store failed; messages never contain a secret."""


def available() -> bool:
    return os.name == "nt"


def target(name: str) -> str:
    prefix = os.environ.get("REAPER_CREDENTIAL_TARGET", "").strip() or "REAPER-AI"
    return f"{prefix}/{name}"


if os.name == "nt":
    from ctypes import wintypes

    class _CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wintypes.DWORD), ("Type", wintypes.DWORD), ("TargetName", wintypes.LPWSTR),
                    ("Comment", wintypes.LPWSTR), ("LastWritten", wintypes.FILETIME),
                    ("CredentialBlobSize", wintypes.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                    ("Persist", wintypes.DWORD), ("AttributeCount", wintypes.DWORD),
                    ("Attributes", ctypes.c_void_p), ("TargetAlias", wintypes.LPWSTR),
                    ("UserName", wintypes.LPWSTR)]

    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _advapi32.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                    ctypes.POINTER(ctypes.POINTER(_CREDENTIAL))]
    _advapi32.CredReadW.restype = wintypes.BOOL
    _advapi32.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIAL), wintypes.DWORD]
    _advapi32.CredWriteW.restype = wintypes.BOOL
    _advapi32.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    _advapi32.CredDeleteW.restype = wintypes.BOOL
    _advapi32.CredFree.argtypes = [ctypes.c_void_p]
    _advapi32.CredFree.restype = None
    _advapi32.CredEnumerateW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                         ctypes.POINTER(ctypes.POINTER(ctypes.POINTER(_CREDENTIAL)))]
    _advapi32.CredEnumerateW.restype = wintypes.BOOL


def _failure(action: str) -> CredentialStoreError:
    return CredentialStoreError(f"{STORE_NAME} {action} failed (Windows error {ctypes.get_last_error()})")


def _unavailable() -> CredentialStoreError:
    return CredentialStoreError("No operating-system credential store is supported on this platform; "
                                "use the provider's environment variable instead")


def read(name: str) -> str | None:
    """Return the stored secret, or None when there is none (or no store on this platform)."""
    if not available():
        return None
    pointer = ctypes.POINTER(_CREDENTIAL)()
    if not _advapi32.CredReadW(target(name), _CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
        if ctypes.get_last_error() == _ERROR_NOT_FOUND:
            return None
        raise _failure("read")
    try:
        credential = pointer.contents
        blob = ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize)
    finally:
        _advapi32.CredFree(pointer)
    try:
        return blob.decode("utf-16-le") or None
    except UnicodeDecodeError as exc:
        raise CredentialStoreError(f"{STORE_NAME} entry {target(name)} is not a REAPER-AI key") from exc


def write(name: str, secret: str) -> None:
    """Create or replace the stored secret for the current user on this machine."""
    if not available():
        raise _unavailable()
    blob = secret.encode("utf-16-le")
    buffer = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    credential = _CREDENTIAL()
    credential.Type = _CRED_TYPE_GENERIC
    credential.TargetName = target(name)
    credential.Comment = "REAPER-AI provider API key"
    credential.CredentialBlobSize = len(blob)
    credential.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
    credential.Persist = _CRED_PERSIST_LOCAL_MACHINE
    credential.UserName = name
    try:
        if not _advapi32.CredWriteW(ctypes.byref(credential), 0):
            raise _failure("write")
    finally:
        ctypes.memset(buffer, 0, len(blob))


def delete(name: str) -> bool:
    """Remove the stored secret; False when there was none."""
    if not available():
        raise _unavailable()
    if _advapi32.CredDeleteW(target(name), _CRED_TYPE_GENERIC, 0):
        return True
    if ctypes.get_last_error() == _ERROR_NOT_FOUND:
        return False
    raise _failure("delete")


# --- Larger secrets (L09: the ChatGPT OAuth token set) ----------------------------------------
# One credential blob holds at most 2,560 bytes, less than an OAuth token set. A bundle is stored
# as UTF-8 parts under a fresh generation, ``<name>/<generation>/<index>``, and the header entry
# ``<name>`` ("<generation> <count> <sha256>") is written last in one CredWrite. Readers follow the
# header and verify the checksum, so a refresh or rotation that rewrites the bundle never exposes a
# mix of old and new parts. After the switch every part that is not of the current generation is
# removed, so parts left behind by an interrupted earlier write (a generation written but never
# switched to, or an old generation whose removal did not finish) do not stay in the store either.
# Callers serialize writes and deletes (chatgpt_auth's refresh lock across processes), so no other
# writer's not-yet-switched generation can exist while stale parts are removed.
_BLOB_BYTES = 2_560
_MAX_PARTS = 16


def _read_raw(target_name: str) -> bytes | None:
    pointer = ctypes.POINTER(_CREDENTIAL)()
    if not _advapi32.CredReadW(target_name, _CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
        if ctypes.get_last_error() == _ERROR_NOT_FOUND:
            return None
        raise _failure("read")
    try:
        credential = pointer.contents
        return ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize)
    finally:
        _advapi32.CredFree(pointer)


def _write_raw(target_name: str, user: str, blob: bytes) -> None:
    buffer = (ctypes.c_ubyte * max(1, len(blob))).from_buffer_copy(blob or b"\0")
    credential = _CREDENTIAL()
    credential.Type = _CRED_TYPE_GENERIC
    credential.TargetName = target_name
    credential.Comment = "REAPER-AI OAuth credentials"
    credential.CredentialBlobSize = len(blob)
    credential.CredentialBlob = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
    credential.Persist = _CRED_PERSIST_LOCAL_MACHINE
    credential.UserName = user
    try:
        if not _advapi32.CredWriteW(ctypes.byref(credential), 0):
            raise _failure("write")
    finally:
        ctypes.memset(buffer, 0, max(1, len(blob)))


def _delete_raw(target_name: str) -> bool:
    if _advapi32.CredDeleteW(target_name, _CRED_TYPE_GENERIC, 0):
        return True
    if ctypes.get_last_error() == _ERROR_NOT_FOUND:
        return False
    raise _failure("delete")


def _header(name: str) -> tuple[str, int, str] | None:
    raw = _read_raw(target(name))
    try:
        generation, count, digest = raw.decode("ascii").split(" ") if raw else ("", "0", "")
        count = int(count)
    except (UnicodeDecodeError, ValueError):
        return None
    if not generation.isalnum() or not 1 <= count <= _MAX_PARTS or len(digest) != 64:
        return None
    return generation, count, digest


def _part(name: str, generation: str, index: int) -> str:
    return f"{target(name)}/{generation}/{index}"


def _stored_parts(name: str) -> list[tuple[str, str]]:
    """(target, generation) of every stored part of a bundle, of any generation."""
    prefix = f"{target(name)}/"
    count = wintypes.DWORD()
    entries = ctypes.POINTER(ctypes.POINTER(_CREDENTIAL))()
    if not _advapi32.CredEnumerateW(f"{prefix}*", 0, ctypes.byref(count), ctypes.byref(entries)):
        if ctypes.get_last_error() == _ERROR_NOT_FOUND:
            return []
        raise _failure("enumerate")
    try:
        names = [entries[index].contents.TargetName or "" for index in range(count.value)]
    finally:
        _advapi32.CredFree(entries)
    parts = []
    for name_found in names:
        if not name_found.casefold().startswith(prefix.casefold()):
            continue
        generation, _, index = name_found[len(prefix):].partition("/")
        # Only entries shaped like this module's parts; nothing else under the prefix is touched.
        if generation.isalnum() and index.isdigit():
            parts.append((name_found, generation))
    return parts


def _remove_stale_parts(name: str, keep: str | None, *, strict: bool = False) -> int:
    """Remove every part not of generation ``keep`` (all parts when None).

    ``keep`` is the generation the header has just been switched to, so the active token set is
    never removed. After a write the removal is best effort: the new bundle is already stored, and
    a failure only leaves the stale parts for the next write or delete. ``strict`` (sign-out)
    reports the failure instead.
    """
    removed = 0
    try:
        for part_target, generation in _stored_parts(name):
            if keep is not None and generation.casefold() == keep.casefold():
                continue
            removed += _delete_raw(part_target)
    except CredentialStoreError:
        if strict:
            raise
    return removed


def read_bundle(name: str) -> str | None:
    """Return a bundle written by ``write_bundle``; None when absent or not consistently readable."""
    if not available():
        return None
    for _ in range(3):
        header = _header(name)
        if header is None:
            return None
        generation, count, digest = header
        parts = [_read_raw(_part(name, generation, index)) for index in range(1, count + 1)]
        if all(part is not None for part in parts):
            data = b"".join(parts)
            if hashlib.sha256(data).hexdigest() == digest:
                try:
                    return data.decode("utf-8")
                except UnicodeDecodeError:
                    return None
        # A writer switched generations meanwhile: follow the new header.
    return None


def write_bundle(name: str, secret: str) -> None:
    """Create or replace a bundle of up to about 40 KB for the current user on this machine."""
    if not available():
        raise _unavailable()
    data = secret.encode("utf-8")
    chunks = [data[index:index + _BLOB_BYTES] for index in range(0, max(1, len(data)), _BLOB_BYTES)]
    if len(chunks) > _MAX_PARTS:
        raise CredentialStoreError("Credential bundle is too large for the credential store")
    generation = uuid.uuid4().hex[:12]
    for index, chunk in enumerate(chunks, 1):
        _write_raw(_part(name, generation, index), name, chunk)
    _write_raw(target(name), name, f"{generation} {len(chunks)} {hashlib.sha256(data).hexdigest()}".encode("ascii"))
    _remove_stale_parts(name, generation)


def delete_bundle(name: str) -> bool:
    """Remove the header and every stored part of any generation; False when there was no header."""
    if not available():
        raise _unavailable()
    found = _delete_raw(target(name))
    _remove_stale_parts(name, None, strict=True)
    return found
