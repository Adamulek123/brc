"""Cross-process slots for the Windows subscription eval, shared across checkouts."""
from contextlib import contextmanager
import ctypes
from ctypes import wintypes
import os

NORMAL_LIMIT = 2
STRESS_LIMIT = 8


@contextmanager
def worker_slot(stress=False, *, pool="BRC-production-eval"):
    """Own a Windows session-local mutex until both turns and cleanup finish."""
    if os.name != "nt":
        raise RuntimeError("The live Codex eval requires Windows")
    import _winapi

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    create.restype = wintypes.HANDLE
    release = kernel.ReleaseMutex
    release.argtypes = [wintypes.HANDLE]
    release.restype = wintypes.BOOL
    handles = []
    try:
        for index in range(STRESS_LIMIT if stress else NORMAL_LIMIT):
            handle = create(None, False, f"Local\\{pool}-{index}")
            if not handle:
                raise ctypes.WinError(ctypes.get_last_error())
            handles.append(handle)
        while True:
            result = _winapi.WaitForMultipleObjects(handles, False, 500)
            if result != _winapi.WAIT_TIMEOUT:
                break
        # A terminated process abandons its mutex. The waiter now owns it.
        index = result - 0x80 if result >= 0x80 else result
        if not 0 <= index < len(handles):
            raise RuntimeError(f"Unexpected slot wait result {result}")
        try:
            yield index
        finally:
            if not release(handles[index]):
                raise ctypes.WinError(ctypes.get_last_error())
    finally:
        for handle in handles:
            _winapi.CloseHandle(handle)
