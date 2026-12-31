import contextlib
import ctypes
import os
import shlex
import sys
from collections.abc import Iterator
from ctypes import wintypes
from pathlib import PureWindowsPath

from .common import Browser

ASSOCF_INIT_IGNOREUNKNOWN = 0x0400
ASSOCF_IS_PROTOCOL = 0x1000
ASSOCSTR_EXECUTABLE = 2
ASSOCSTR_FRIENDLYAPPNAME = 4
ASSOCSTR_PROGID = 20
HRESULT_NO_ASSOCIATION = 0x80070483  # HRESULT_FROM_WIN32(ERROR_NO_ASSOCIATION)

WINDOWS_REGISTRY_BROWSER_NAMES = {
    "Ablaze Floorp": "floorp",
    "Basilisk": "basilisk",
    "Brave": "brave",
    "Brave Beta": "brave-beta",
    "Brave Nightly": "brave-nightly",
    "Chromium": "chromium",
    "Firefox": "firefox",
    "Firefox Developer Edition": "firefox-developer",
    "Firefox Nightly": "firefox-nightly",
    "Google Chrome": "chrome",
    "Google Chrome Canary": "chrome-canary",
    "Internet Explorer": "msie",
    "LibreWolf": "librewolf",
    "Microsoft Edge": "msedge",
    "Microsoft Edge Beta": "msedge-beta",
    "Microsoft Edge Dev": "msedge-dev",
    "Microsoft Edge Canary": "msedge-canary",
    "Mozilla Firefox": "firefox",
    "Opera Stable": "opera",
    "Opera beta": "opera-beta",
    "Opera developer": "opera-developer",
    "Pale Moon": "pale-moon",
    "Waterfox": "waterfox",
}


def _query_association(protocol: str, field: int) -> str | None:
    """Return None only for a missing association. Other query failures raise OSError."""
    if sys.platform != "win32":
        raise OSError("Windows associations are unavailable")

    # Indexing gives us a private function object without changing ctypes' shared prototype.
    try:
        query = ctypes.windll.shlwapi["AssocQueryStringW"]
    except AttributeError as error:
        raise OSError("AssocQueryStringW is unavailable") from error
    query.argtypes = (
        wintypes.DWORD,
        wintypes.INT,
        wintypes.LPCWSTR,
        wintypes.LPCWSTR,
        wintypes.LPWSTR,
        wintypes.LPDWORD,
    )
    query.restype = wintypes.LONG
    verb = "open" if field == ASSOCSTR_EXECUTABLE else None
    args = (ASSOCF_IS_PROTOCOL | ASSOCF_INIT_IGNOREUNKNOWN, field, protocol, verb)
    size = wintypes.DWORD()
    status = query(*args, None, ctypes.byref(size))
    if status & 0xFFFFFFFF == HRESULT_NO_ASSOCIATION:
        return None
    # A null output buffer returns S_FALSE and the required size in characters.
    if status != 1 or not size.value:
        raise OSError("Cannot determine association size")
    value = ctypes.create_unicode_buffer(size.value)
    if query(*args, value, ctypes.byref(size)) != 0 or not value.value:
        raise OSError("Cannot read association")
    return value.value


def get_default() -> Browser | None:
    """Match the current user's web handler to a browser installation."""
    protocol = "https"
    try:
        executable = _query_association(protocol, ASSOCSTR_EXECUTABLE)
        if executable is None:
            # A registered handler (e.g. a packaged app) need not expose an executable.
            if _query_association(protocol, ASSOCSTR_PROGID) is not None:
                return None
            protocol = "http"
            executable = _query_association(protocol, ASSOCSTR_EXECUTABLE)
    except OSError:
        return None
    if not executable or not PureWindowsPath(executable).is_absolute():
        return None

    with contextlib.suppress(OSError):
        for browser in browsers():
            if browser["path"] == executable:
                return browser
            # Match short paths and other aliases without assuming case insensitivity.
            with contextlib.suppress(OSError):
                if os.path.samefile(executable, browser["path"]):
                    return browser

    # Protocol handlers need not register in the legacy StartMenuInternet list.
    if not os.path.isfile(executable):
        return None
    try:
        name = _query_association(protocol, ASSOCSTR_FRIENDLYAPPNAME)
    except OSError:
        return None
    if not name or name not in WINDOWS_REGISTRY_BROWSER_NAMES:
        return None
    version = ""
    with contextlib.suppress(OSError):
        version = _get_file_version(executable)
    return Browser(
        browser_type=WINDOWS_REGISTRY_BROWSER_NAMES[name], path=executable, display_name=name, version=version
    )


def browsers() -> Iterator[Browser]:  # type: ignore[return]
    if sys.platform == "win32":
        import winreg

        yield from _win32_browsers_from_registry(winreg.HKEY_CURRENT_USER, winreg.KEY_READ)
        yield from _win32_browsers_from_registry(winreg.HKEY_LOCAL_MACHINE, winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
        yield from _win32_browsers_from_registry(winreg.HKEY_LOCAL_MACHINE, winreg.KEY_READ | winreg.KEY_WOW64_32KEY)


def _win32_browsers_from_registry(tree: int, access: int) -> Iterator[Browser]:  # type: ignore[return]
    if sys.platform == "win32":
        import winreg

        with contextlib.suppress(FileNotFoundError):
            with winreg.OpenKey(tree, r"Software\Clients\StartMenuInternet", access=access) as hkey:
                i = 0
                while True:
                    try:
                        subkey = winreg.EnumKey(hkey, i)
                        i += 1
                    except OSError:
                        break

                    try:
                        display_name = winreg.QueryValue(hkey, subkey)
                        if not display_name or not isinstance(display_name, str):  # pragma: no cover
                            display_name = subkey
                    except OSError:  # pragma: no cover
                        display_name = subkey

                    try:
                        cmd = winreg.QueryValue(hkey, rf"{subkey}\shell\open\command")
                        cmd = shlex.split(cmd, posix=False)[0].strip('"')
                        os.stat(cmd)
                    except (OSError, AttributeError, TypeError, ValueError, IndexError):  # pragma: no cover
                        continue

                    yield Browser(
                        browser_type=WINDOWS_REGISTRY_BROWSER_NAMES.get(display_name, "unknown"),
                        path=cmd,
                        display_name=display_name,
                        version=_get_file_version(cmd),
                    )


class VS_FIXEDFILEINFO(ctypes.Structure):
    _fields_ = [
        ("dwSignature", wintypes.DWORD),
        ("dwStrucVersion", wintypes.DWORD),
        ("dwFileVersionMS", wintypes.DWORD),
        ("dwFileVersionLS", wintypes.DWORD),
        ("dwProductVersionMS", wintypes.DWORD),
        ("dwProductVersionLS", wintypes.DWORD),
        ("dwFileFlagsMask", wintypes.DWORD),
        ("dwFileFlags", wintypes.DWORD),
        ("dwFileOS", wintypes.DWORD),
        ("dwFileType", wintypes.DWORD),
        ("dwFileSubtype", wintypes.DWORD),
        ("dwFileDateMS", wintypes.DWORD),
        ("dwFileDateLS", wintypes.DWORD),
    ]


def _get_file_version(file_path: str) -> str:
    if sys.platform == "win32":
        if not (size := ctypes.windll.version.GetFileVersionInfoSizeW(file_path, None)):
            return ""

        buffer = ctypes.create_string_buffer(size)

        if not ctypes.windll.version.GetFileVersionInfoW(file_path, 0, size, buffer):
            return ""

        lplp_buffer = ctypes.c_void_p()
        u_len = wintypes.UINT()
        ctypes.windll.version.VerQueryValueW(buffer, "\\", ctypes.byref(lplp_buffer), ctypes.byref(u_len))

        if not lplp_buffer.value:
            return ""

        ffi = ctypes.cast(lplp_buffer.value, ctypes.POINTER(VS_FIXEDFILEINFO)).contents

        dw_file_version_ms = ffi.dwFileVersionMS
        dw_file_version_ls = ffi.dwFileVersionLS

        major = (dw_file_version_ms >> 16) & 0xFFFF
        minor = dw_file_version_ms & 0xFFFF
        build = (dw_file_version_ls >> 16) & 0xFFFF
        revision = dw_file_version_ls & 0xFFFF

        return f"{major}.{minor}.{build}.{revision}"

    return ""
