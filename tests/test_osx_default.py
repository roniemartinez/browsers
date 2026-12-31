import plistlib
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from browsers import osx


@pytest.fixture
def app(tmp_path: Path) -> Path:
    app = tmp_path / "Custom Browser.app"
    executable = app / "Contents" / "MacOS" / "browser"
    executable.parent.mkdir(parents=True)
    executable.touch()
    executable.chmod(0o755)
    return app


@pytest.mark.parametrize(
    "bundle_id,browser,schemes",
    [("com.google.chrome", "chrome", ["https:"]), ("com.apple.Safari", "safari", ["https:", "http:"])],
)
def test_default_app(app: Path, bundle_id: str, browser: str, schemes: list[str]) -> None:
    plist = {
        "CFBundleIdentifier": bundle_id,
        "CFBundleExecutable": "browser",
        "CFBundleDisplayName": "Custom Browser",
        "CFBundleShortVersionString": "120.0",
    }
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps(plist, fmt=plistlib.FMT_BINARY))
    responses = [f"{app}\n"] if len(schemes) == 1 else ["\n", f"{app}\n"]
    with patch("subprocess.check_output", side_effect=responses) as query:
        result = osx.get_default()

    assert [call.args[0][-1] for call in query.call_args_list] == schemes
    assert result is not None
    assert result["browser_type"] == browser
    assert Path(result["path"]) == (app if browser == "safari" else app / "Contents" / "MacOS" / "browser")
    assert result["display_name"] == "Custom Browser"
    assert result["version"] == "120.0"


@pytest.mark.parametrize(
    "data",
    [
        b"invalid",
        plistlib.dumps({"CFBundleIdentifier": "unknown", "CFBundleExecutable": "browser"}),
        plistlib.dumps({"CFBundleIdentifier": "org.mozilla.firefox", "CFBundleExecutable": "missing"}),
    ],
)
def test_unresolved_https_app(app: Path, data: bytes) -> None:
    (app / "Contents" / "Info.plist").write_bytes(data)
    with patch("subprocess.check_output", return_value=str(app)) as query:
        assert osx.get_default() is None
        query.assert_called_once()


@pytest.mark.parametrize(
    "responses", [["\n", "\n"], [FileNotFoundError()], [subprocess.TimeoutExpired("osascript", 5)]]
)
def test_no_default_app(responses: list[str | Exception]) -> None:
    with patch("subprocess.check_output", side_effect=responses):
        assert osx.get_default() is None
