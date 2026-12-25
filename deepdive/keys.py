"""API keys in the Windows Credential Manager (the user's own profile, encrypted by Windows).
Never written to the project folder, the settings file or a log. On other systems keys are only held in memory (or read from DEEPDIVE_KEY_<PROVIDER>)."""
from __future__ import annotations

import ctypes
import os
import sys

_mem: dict[str, str] = {}
PREFIX = "DeepDive/"


def _win():
    import ctypes.wintypes as wt

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [("Flags", wt.DWORD), ("Type", wt.DWORD), ("TargetName", wt.LPWSTR), ("Comment", wt.LPWSTR), ("LastWritten", wt.FILETIME), ("CredentialBlobSize", wt.DWORD),
                    ("CredentialBlob", ctypes.c_void_p), ("Persist", wt.DWORD), ("AttributeCount", wt.DWORD), ("Attributes", ctypes.c_void_p), ("TargetAlias", wt.LPWSTR), ("UserName", wt.LPWSTR)]
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    a.CredWriteW.argtypes = [ctypes.POINTER(CREDENTIAL), wt.DWORD]
    a.CredReadW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.POINTER(ctypes.POINTER(CREDENTIAL))]
    a.CredDeleteW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD]
    a.CredFree.argtypes = [ctypes.c_void_p]
    a.CredFree.restype = None
    return a, CREDENTIAL


def put(provider: str, key: str) -> None:
    key = key.strip()
    if not key:
        return drop(provider)
    if any(ord(c) < 33 or ord(c) > 126 for c in key) or len(key) > 1000:
        raise ValueError("this does not look like an API key (spaces or other letters in it)")
    if sys.platform != "win32":
        _mem[provider] = key
        return None
    a, C = _win()
    b = ctypes.create_string_buffer(key.encode(), len(key))
    c = C(Type=1, TargetName=PREFIX + provider, CredentialBlobSize=len(key), CredentialBlob=ctypes.cast(b, ctypes.c_void_p), Persist=2, UserName="DeepDive")  # generic, kept on this computer
    if not a.CredWriteW(ctypes.byref(c), 0):
        raise OSError(f"Windows could not store the key (error {ctypes.get_last_error()})")
    return None


def get(provider: str) -> str:
    if v := os.environ.get(f"DEEPDIVE_KEY_{provider.upper()}"):
        return v.strip()
    if sys.platform != "win32":
        return _mem.get(provider, "")
    a, C = _win()
    p = ctypes.POINTER(C)()
    if not a.CredReadW(PREFIX + provider, 1, 0, ctypes.byref(p)):
        return ""
    try:
        return ctypes.string_at(p.contents.CredentialBlob, p.contents.CredentialBlobSize).decode()
    finally:
        a.CredFree(p)


def drop(provider: str) -> None:
    _mem.pop(provider, None)
    if sys.platform == "win32":
        _win()[0].CredDeleteW(PREFIX + provider, 1, 0)
