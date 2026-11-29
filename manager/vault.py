#!/usr/bin/env python3
"""
Credentials vault for the Manager (stdlib only, Windows-only).

Secrets live in the Windows Credential Manager, encrypted by DPAPI and
tied to the Windows user account -- even copied files reveal nothing.
The Manager stores only *references* (vault targets) in its JSON; secrets
are resolved at use time, in memory only, and never logged, returned by
the API, or written to disk.

Target naming: "agentworkstation:<area>:<id>"
  e.g. agentworkstation:server:s_a1b2c3
       agentworkstation:github:pat
       agentworkstation:email:main
       agentworkstation:calendar:google

API:
    vault_set(target, username, secret)
    vault_get(target) -> (username, secret)   # raises VaultError if missing
    vault_delete(target)
    vault_exists(target) -> bool

For tests, set vault._test_backend to a dict-like fake implementing
set/get/delete/exists -- the real Windows vault is never touched then.
"""

import sys

_test_backend = None  # tests may inject a fake here


class VaultError(Exception):
    """Vault unavailable, or the requested credential is missing."""


def _ensure_windows():
    if _test_backend is not None:
        return
    if sys.platform != "win32":
        raise VaultError(
            "the credentials vault needs Windows Credential Manager "
            "(this machine is not Windows)"
        )


def vault_set(target, username, secret):
    """Store a credential. Secret is DPAPI-encrypted by Windows."""
    target = (target or "").strip()
    username = (username or "").strip()
    if not target:
        raise VaultError("vault target is required")
    if not secret:
        raise VaultError("secret is required")
    if _test_backend is not None:
        _test_backend["set"](target, username, secret)
        return
    _ensure_windows()
    _win_set(target, username, secret)


def vault_get(target):
    """Return (username, secret). Raises VaultError if missing."""
    target = (target or "").strip()
    if not target:
        raise VaultError("vault target is required")
    if _test_backend is not None:
        return _test_backend["get"](target)
    _ensure_windows()
    return _win_get(target)


def vault_delete(target):
    target = (target or "").strip()
    if not target:
        raise VaultError("vault target is required")
    if _test_backend is not None:
        _test_backend["delete"](target)
        return
    _ensure_windows()
    _win_delete(target)


def vault_exists(target):
    try:
        vault_get(target)
        return True
    except VaultError:
        return False


# ---------------------------------------------------------------------------
# Windows implementation (ctypes -> advapi32). Never imported on other OSes.
# ---------------------------------------------------------------------------
def _advapi():
    import ctypes
    from ctypes import wintypes

    adv = ctypes.WinDLL("advapi32", use_last_error=True)

    class CREDENTIALW(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    PCREDENTIALW = ctypes.POINTER(CREDENTIALW)

    adv.CredWriteW.argtypes = [PCREDENTIALW, wintypes.DWORD]
    adv.CredWriteW.restype = wintypes.BOOL
    adv.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                              ctypes.POINTER(PCREDENTIALW)]
    adv.CredReadW.restype = wintypes.BOOL
    adv.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    adv.CredDeleteW.restype = wintypes.BOOL
    adv.CredFree.argtypes = [ctypes.c_void_p]
    adv.CredFree.restype = None

    return adv, CREDENTIALW, PCREDENTIALW


_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2


def _win_set(target, username, secret):
    adv, CREDENTIALW, _ = _advapi()
    import ctypes
    blob = secret.encode("utf-16-le")
    blob_buf = (ctypes.c_byte * len(blob))(*blob)
    cred = CREDENTIALW()
    cred.Flags = 0
    cred.Type = _CRED_TYPE_GENERIC
    cred.TargetName = target
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = blob_buf
    cred.Persist = _CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = username
    # keep a reference alive for the duration of the call
    cred._blob_buf = blob_buf
    if not adv.CredWriteW(ctypes.byref(cred), 0):
        raise VaultError("CredWriteW failed for %r" % target)


def _win_get(target):
    adv, _, PCREDENTIALW = _advapi()
    import ctypes
    pcred = PCREDENTIALW()
    if not adv.CredReadW(target, _CRED_TYPE_GENERIC, 0, ctypes.byref(pcred)):
        raise VaultError("no credential stored for %r" % target)
    try:
        cred = pcred.contents
        size = cred.CredentialBlobSize
        raw = ctypes.string_at(cred.CredentialBlob, size)
        secret = raw.decode("utf-16-le")
        username = cred.UserName or ""
        return username, secret
    finally:
        adv.CredFree(pcred)


def _win_delete(target):
    adv, _, _ = _advapi()
    if not adv.CredDeleteW(target, _CRED_TYPE_GENERIC, 0):
        raise VaultError("no credential stored for %r" % target)
