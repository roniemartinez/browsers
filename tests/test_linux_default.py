import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from browsers import Browser, get_default, linux

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="linux-only")


@pytest.fixture
def applications(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "user"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "system"))
    directory = tmp_path / "user" / "applications"
    directory.mkdir(parents=True)
    return directory


def test_default_desktop_id(applications: Path, tmp_path: Path) -> None:
    system = tmp_path / "system" / "applications"
    system.mkdir(parents=True)
    entry = f'[Desktop Entry]\nCategories=WebBrowser;\nExec="{sys.executable}" %U\n'
    (system / "chosen.desktop").write_text(entry + "Name=Chromium\n", encoding="utf-8")
    (applications / "other.desktop").write_text(entry + "Name=Google Chrome\n", encoding="utf-8")
    selected = applications / "chosen.desktop"
    selected.write_text(entry + "Name=Firefox\n", encoding="utf-8")

    with (
        patch("subprocess.check_output", return_value="chosen.desktop\n") as query,
        patch("subprocess.run", return_value=subprocess.CompletedProcess([], 0, stdout="Firefox 128.0\n")) as run,
    ):
        assert get_default() == Browser(
            browser_type="firefox", path=sys.executable, display_name="Firefox", version="128.0"
        )
        assert query.call_args.args[0] == ["xdg-settings", "get", "default-web-browser"]
        selected.write_text(entry + "Name=Firefox\nHidden=true\n", encoding="utf-8")
        assert get_default() is None
        run.assert_called_once()


def test_default_without_discovery_categories(applications: Path) -> None:
    entry = applications / "browser.desktop"
    entry.write_text(
        "[Desktop Entry]\nType=Application\nName=Firefox\nMimeType=x-scheme-handler/https;\n"
        f'Exec="{sys.executable}" %u\n',
        encoding="utf-8",
    )
    with (
        patch.object(linux, "XDG_DATA_LOCATIONS", [str(applications)]),
        patch("subprocess.check_output", return_value=entry.name),
    ):
        result = get_default()
        assert result and result["browser_type"] == "firefox"
        assert list(linux.browsers()) == []


def test_default_without_home(applications: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HOME", raising=False)
    entry = applications / "browser.desktop"
    entry.write_text("[Desktop Entry]\nName=Firefox\nExec=/bin/true\n", encoding="utf-8")
    with patch("pwd.getpwuid", side_effect=KeyError), patch("subprocess.check_output", return_value=entry.name):
        result = get_default()
        assert result and result["path"] == "/bin/true"


@pytest.mark.parametrize(
    "responses, scheme",
    [
        ([FileNotFoundError(), "vendor-browser.desktop"], "https"),
        ([subprocess.TimeoutExpired("xdg-settings", 5), "", "vendor-browser.desktop"], "http"),
    ],
)
def test_mime_fallback(applications: Path, responses: list[object], scheme: str) -> None:
    vendor = applications / "vendor"
    vendor.mkdir()
    (vendor / "browser.desktop").write_text(
        f'[Desktop Entry]\nName=Firefox\nGenericName=Web Browser\nExec=env KEY=value "{sys.executable}" %u',
        encoding="utf-8",
    )
    with patch("subprocess.check_output", side_effect=responses) as query:
        result = get_default()
        assert result and result["path"] == sys.executable
        assert query.call_args.args[0] == ["xdg-mime", "query", "default", f"x-scheme-handler/{scheme}"]


@pytest.mark.parametrize("output", ["", OSError(), "missing.desktop", "broken.desktop", "unknown.desktop", "*.desktop"])
def test_unresolved_default(applications: Path, output: str | Exception) -> None:
    (applications / "broken.desktop").write_text("broken", encoding="utf-8")
    for name in ("Firefox", "Unknown"):
        (applications / f"{name.lower()}.desktop").write_text(
            f'[Desktop Entry]\nName={name}\nCategories=WebBrowser;\nExec="{sys.executable}" %u', encoding="utf-8"
        )
    with patch("subprocess.check_output", side_effect=[output] * 3) as query, patch("subprocess.run") as run:
        assert get_default() is None
        if isinstance(output, str) and output:
            query.assert_called_once()
        run.assert_not_called()


def test_default_and_discovery_use_the_same_program(applications: Path) -> None:
    entry = applications / "browser.desktop"
    header = "[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\nTryExec=/bin/true\n"
    entry.write_text(header + f'Exec="{sys.executable}" %u\n', encoding="utf-8")
    with (
        patch.object(linux, "XDG_DATA_LOCATIONS", [str(applications)]),
        patch("subprocess.check_output", return_value=entry.name),
    ):
        result = get_default()
        assert result and result["path"] == sys.executable
        assert list(linux.browsers()) == [result]

        entry.write_text(header + "Exec=/missing/browser --profile /bin/echo\n", encoding="utf-8")
        with patch("subprocess.run") as run:
            assert get_default() is None
            run.assert_not_called()
