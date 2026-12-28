import ctypes
import os
import shlex
import sys
from ctypes import wintypes
from typing import Any
from unittest.mock import call, patch

import pytest

from browsers import Browser, windows


@pytest.mark.parametrize("protocol", ["https", "http"])
def test_windows_default(protocol: str) -> None:
    path = r"C:\Program Files\用户\Firefox\firefox.exe"
    expected = Browser(browser_type="firefox", path=path, display_name="Mozilla Firefox", version="125.0")

    def query(flags: int, field: int, scheme: str, verb: str | None, output: Any, size: Any) -> int:
        assert flags == 0x1400
        assert verb == ("open" if field == 2 else None)
        if scheme != protocol:
            return -2147023741  # HRESULT_FROM_WIN32(ERROR_NO_ASSOCIATION), as a signed LONG
        if output is None:
            ctypes.cast(size, wintypes.LPDWORD).contents.value = len(path) + 1
            return 1
        output.value = path
        return 0

    with (
        patch.object(windows, "sys", platform="win32"),
        patch.object(ctypes, "windll", create=True) as dll,
        patch.object(windows, "browsers", return_value=iter([expected])),
    ):
        association = dll.shlwapi["AssocQueryStringW"]
        association.side_effect = query
        assert windows.get_default() == expected
        calls = [("https", 2), ("https", 20)] if protocol == "http" else []
        assert [(c.args[2], c.args[1]) for c in association.call_args_list] == [*calls, (protocol, 2), (protocol, 2)]


def test_windows_file_alias() -> None:
    path = r"C:\Program Files\Firefox\firefox.exe"
    expected = Browser(browser_type="firefox", display_name="Mozilla Firefox", path=path, version="125.0")
    with (
        patch.object(windows, "_query_association", return_value=r"C:\PROGRA~1\Firefox\firefox.exe"),
        patch.object(windows, "browsers", return_value=iter([expected])),
        patch("os.path.samefile", return_value=True),
    ):
        assert windows.get_default() == expected


@pytest.mark.parametrize("results", [[None, "AppX123"], [PermissionError()], [None, None, None]])
def test_windows_no_executable(results: list[str | None | OSError]) -> None:
    with patch.object(windows, "_query_association", side_effect=results):
        assert windows.get_default() is None


@pytest.mark.parametrize("name", ["Firefox", "Unknown"])
def test_windows_without_registry_entry(name: str) -> None:
    path = r"C:\Portable\browser.exe"
    with (
        patch.object(windows, "_query_association", side_effect=[path, name]) as query,
        patch.object(windows, "browsers", side_effect=PermissionError()),
        patch("os.path.isfile", return_value=True),
        patch.object(windows, "_get_file_version", return_value="122.0"),
    ):
        expected = Browser(browser_type="firefox", display_name="Firefox", path=path, version="122.0")
        assert windows.get_default() == (expected if name == "Firefox" else None)
        assert query.call_args_list == [call("https", 2), call("https", 4)]


def test_windows_native_default() -> None:
    if sys.platform != "win32":
        pytest.skip("windows-only")

    # Compare with the shell's open command, independently of the executable query.
    command = ctypes.create_unicode_buffer(32768)
    size = wintypes.DWORD(len(command))
    status = ctypes.windll.shlwapi.AssocQueryStringW(0x1400, 1, "https", "open", command, ctypes.byref(size))
    if status or not command.value:
        pytest.skip("Windows has no accessible HTTPS command")
    path = shlex.split(os.path.expandvars(command.value), posix=False)[0].strip('"')
    if not os.path.isfile(path) or os.path.basename(path).lower() not in {"chrome.exe", "firefox.exe", "msedge.exe"}:
        pytest.skip("No known HTTPS browser for this native check")
    result = windows.get_default()
    assert result is not None and os.path.samefile(result["path"], path)
