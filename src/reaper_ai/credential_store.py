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
import os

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
