import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from browsers import Browser, get, get_default, launch, linux

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="linux-only")


@pytest.fixture
def applications(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "user"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "system"))
    directory = tmp_path / "user" / "applications"
    directory.mkdir(parents=True)
    monkeypatch.setattr(linux, "XDG_DATA_LOCATIONS", [str(directory)])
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
    with patch("subprocess.check_output", return_value=entry.name):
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


@pytest.mark.parametrize("prefix", ["", "env -u LD_LIBRARY_PATH ", "env -- ", "env --unset=DISPLAY -- KEY=value "])
def test_default_and_discovery_use_the_same_program(applications: Path, prefix: str) -> None:
    entry = applications / "browser.desktop"
    header = "[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\nTryExec=/bin/true\n"
    entry.write_text(header + f'Exec={prefix}"{sys.executable}" %u\n', encoding="utf-8")
    with patch("subprocess.check_output", return_value=entry.name):
        result = get_default()
        assert result and result["path"] == sys.executable
        assert list(linux.browsers()) == [result]

        entry.write_text(header + f"Exec={prefix}/missing/browser --profile /bin/echo\n", encoding="utf-8")
        with patch("subprocess.run") as run:
            assert get_default() is None
            run.assert_not_called()


def test_direct_command_uses_desktop_path(applications: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PATH", "bin")
    work = tmp_path / "work"
    for directory, version in [(tmp_path, "111.0"), (work, "222.0")]:
        program = directory / "bin" / "browser"
        program.parent.mkdir(parents=True)
        program.write_text(
            f'#!/bin/sh\necho "Firefox {version}"\n[ "$1" = --version ] || echo ok > launched\n', encoding="utf-8"
        )
        program.chmod(0o755)
    entry = applications / "browser.desktop"
    entry.write_text(
        f"[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\nPath={work}\nExec=browser %u\n", encoding="utf-8"
    )
    with patch("subprocess.check_output", return_value=entry.name):
        result = get_default()
        assert result and result["path"] == str(work / "bin" / "browser") and result["version"] == "222.0"
        assert get("firefox") == result
        process = launch("firefox")
        assert process is not None and process.wait(timeout=5) == 0
        assert (work / "launched").is_file()


@pytest.mark.parametrize("option", ["-i", "--ignore-environment", "-u PATH", "--unset=PATH"])
def test_env_resets_search_path(
    applications: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, option: str
) -> None:
    program = tmp_path / "pybrowsers-test-browser"
    program.symlink_to(sys.executable)
    monkeypatch.setenv("PATH", str(tmp_path), prepend=os.pathsep)
    entry = applications / "browser.desktop"
    header = f"[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\nExec=env {option} "

    with patch("subprocess.check_output", return_value=entry.name):
        entry.write_text(header + f"{program.name} %u\n", encoding="utf-8")
        assert get_default() is None
        assert list(linux.browsers()) == []

        entry.write_text(header + f'"PATH={tmp_path}" {program.name} %u\n', encoding="utf-8")
        result = get_default()
        assert result and result["path"] == str(program)
        assert list(linux.browsers()) == [result]


@pytest.mark.parametrize("command", ['-C "other dir" ./browser', '--chdir="other dir" PATH=. browser'])
def test_env_chdir(applications: Path, tmp_path: Path, command: str) -> None:
    folder = tmp_path / "other dir"
    folder.mkdir()
    program = folder / "browser"
    program.write_text('#!/bin/sh\n[ -x ./browser ] || exit 1\necho "Firefox 3.0"\n', encoding="utf-8")
    program.chmod(0o755)
    entry = applications / "browser.desktop"
    entry.write_text(
        f"[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\nPath={tmp_path}\nExec=env {command} %u\n",
        encoding="utf-8",
    )
    with patch("subprocess.check_output", return_value=entry.name):
        expected = Browser(browser_type="firefox", display_name="Firefox", path=str(program), version="3.0")
        assert get_default() == get("firefox") == expected
        process = launch("firefox")
        assert process is not None and process.wait(timeout=5) == 0


@pytest.mark.parametrize("option", ["--chdir=", "--chdir=missing"])
def test_env_invalid_chdir(tmp_path: Path, option: str) -> None:
    args = [option, sys.executable]
    assert linux._env_command("/usr/bin/env", args, "browser.desktop", "Firefox", str(tmp_path)) is None


@pytest.mark.parametrize("options", [["-a", "PATH"], ["--argv0=name=value"]])
def test_env_argv0(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, options: list[str]) -> None:
    program = tmp_path / "pybrowsers-test-browser"
    program.symlink_to(sys.executable)
    monkeypatch.setenv("PATH", str(tmp_path))
    # Check forwarding even on systems where env does not yet support -a.
    args = [*options, program.name, "%u"]
    assert linux._env_command("/usr/bin/env", args, "browser.desktop", "Firefox", None) == (
        str(program),
        ("/usr/bin/env", *options, str(program)),
    )


def test_env_does_not_fall_back_to_another_executable(applications: Path, tmp_path: Path) -> None:
    broken = tmp_path / "browser"
    broken.write_text(f"#!{tmp_path}/missing-interpreter\n", encoding="utf-8")
    broken.chmod(0o755)
    (applications / "browser").symlink_to(sys.executable)
    entry = applications / "browser.desktop"
    entry.write_text(
        "[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\n"
        f'Exec=env "PATH={tmp_path}:{applications}" browser %u\n',
        encoding="utf-8",
    )
    with patch("subprocess.check_output", return_value=entry.name), patch("browsers.subprocess") as child:
        result = get_default()
        assert result and result["path"] == str(broken) and result["version"] == ""
        launch("firefox")
        assert child.Popen.call_args.args[0][-1] == str(broken)


def test_env_program_path_with_equals(tmp_path: Path) -> None:
    program = tmp_path / "bin=1" / "browser"
    program.parent.mkdir()
    program.symlink_to(sys.executable)
    args = [f"PATH={program.parent}", program.name]
    assert linux._env_command("/usr/bin/env", args, "browser.desktop", "Firefox", None) == (
        str(program),
        ("/usr/bin/env", *args),
    )
    args[0] += f":{tmp_path}"
    assert linux._env_command("/usr/bin/env", args, "browser.desktop", "Firefox", None) is None


def test_env_version_probes_include_assignments_and_working_directory(applications: Path) -> None:
    for i, (profile, cwd) in enumerate([("a", ""), ("a", ""), ("b", ""), ("a", str(applications))]):
        name = "Firefox Web Browser" if i == 1 else "Firefox"
        (applications / f"{i}.desktop").write_text(
            f"[Desktop Entry]\nName={name}\nCategories=WebBrowser;\nPath={cwd}\nExec=env PROFILE={profile} /bin/true\n",
            encoding="utf-8",
        )
    with patch.object(linux, "_get_version", return_value="1.0") as probe:
        records = list(linux.browsers())
        assert sorted(b["display_name"] for b in records) == ["Firefox"] * 3 + ["Firefox Web Browser"]
        assert all(b["version"] == "1.0" for b in records)
        assert probe.call_count == 3


@pytest.mark.parametrize(
    "options, kept",
    [
        ("-i", ""),
        ("--ignore-environment", ""),
        ("-", ""),
        ("-u REMOVE_ME", "parent"),
        ("--unset=REMOVE_ME --", "parent"),
    ],
)
def test_env_for_version_and_launch(
    applications: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, options: str, kept: str
) -> None:
    monkeypatch.setenv("REMOVE_ME", "parent")
    monkeypatch.setenv("KEEP_ME", "parent")
    program = tmp_path / "bin" / "browser"
    program.parent.mkdir()
    program.write_text(
        r"""#!/bin/sh
[ -z "${REMOVE_ME+x}" ] && [ "$PROFILE" = "Firefox 100%" ] && [ -x bin/browser ] || exit 1
if [ "$1" = "--version" ]; then
    echo "Firefox 128.0"
else
    printf '%s\n' "$HINT" "$KEEP_ME" "$@" > launched
fi
""",
        encoding="utf-8",
    )
    program.chmod(0o755)
    entry = applications / "browser %c.desktop"
    entry.write_text(
        f"[Desktop Entry]\nName=Firefox\nCategories=WebBrowser;\nPath={tmp_path}\n"
        f'Exec=env {options} PATH=bin HINT=%k "PROFILE=%c 100%%" browser %u\n',
        encoding="utf-8",
    )
    with patch("subprocess.check_output", return_value=entry.name):
        expected = Browser(browser_type="firefox", display_name="Firefox", path=str(program), version="128.0")
        assert get_default() == get("firefox", "128.*") == expected
        assert launch("firefox", "127.*") is None
        process = launch("firefox", "128.*", args=["--private-window"], url="https://example.org")
        assert process is not None and process.wait(timeout=5) == 0
    args = (tmp_path / "launched").read_text(encoding="utf-8").splitlines()
    assert args == [str(entry), kept, "--private-window", "https://example.org"]
    assert os.environ["REMOVE_ME"] == "parent"
