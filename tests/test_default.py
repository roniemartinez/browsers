from unittest.mock import patch

import pytest

import browsers
from browsers import Browser, get_default, linux, osx, windows


@pytest.mark.parametrize("platform,backend", [("linux", linux), ("darwin", osx), ("win32", windows)])
def test_get_default(platform: str, backend: browsers._BrowserBackend) -> None:
    first = Browser(browser_type="chrome", path="/first/chrome", display_name="Google Chrome", version="120.0")
    second = Browser(browser_type="chrome", path="/second/chrome", display_name="Google Chrome", version="121.0")
    with (
        patch.object(browsers, "sys", platform=platform),
        patch.object(backend, "get_default", side_effect=[second, first, None]),
        patch.object(backend, "browsers", return_value=[first, second]) as installed,
    ):
        assert get_default() == second
        assert get_default() == first
        assert get_default() is None
        installed.assert_not_called()
        assert list(browsers.browsers()) == [first, second]
        assert browsers.get("chrome") == first
        assert browsers.get("chrome", version="121.*") == second


def test_unsupported_platform() -> None:
    with patch.object(browsers, "sys", platform="unsupported"):
        assert get_default() is None
        assert list(browsers.browsers()) == []
