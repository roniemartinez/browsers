import configparser
import getopt
import glob
import os
import re
import shlex
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import NamedTuple

from .common import Browser

IGNORE_LIST = ("kfmclient",)

LINUX_DESKTOP_BROWSER_NAMES = {
    "Brave": "brave",
    "Brave Web Browser": "brave",
    "Brave Web Browser (beta)": "brave-beta",
    "Brave Web Browser (nightly)": "brave-nightly",
    "Floorp": "floorp",
    "Google Chrome": "chrome",
    "Google Chrome dev": "chrome-dev",
    "Google Chrome (unstable)": "chrome-dev",
    "Chromium": "chromium",
    "Chromium Web Browser": "chromium",
    "Falkon": "falkon",
    "Firefox": "firefox",
    "Firefox Web Browser": "firefox",
    "Konqueror": "konqueror",
    "LibreWolf": "librewolf",
    "Microsoft Edge": "msedge",
    "Microsoft Edge (dev)": "msedge-dev",
    "Opera": "opera",
    "Opera beta": "opera-beta",
    "Opera developer": "opera-developer",
    "Ungoogled Chromium": "ungoogled-chromium",
    "Vivaldi": "vivaldi",
    "Waterfox": "waterfox",
    "Yandex Browser": "yandex",
    "Zen Browser": "zen",
}

_EXTRA_APPLICATION_DIRS = (
    "/var/lib/snapd/desktop/applications",
    # Flatpak
    "~/.local/share/flatpak/exports/share/applications",
    "/var/lib/flatpak/exports/share/applications",
)

XDG_DATA_LOCATIONS = ("~/.local/share/applications", "/usr/share/applications", *_EXTRA_APPLICATION_DIRS)

VERSION_PATTERN = re.compile(r"\b(\S+\.\S+)\b")  # simple pattern assuming all version strings have a dot on them


class _BrowserCommand(NamedTuple):
    """Keep the launch arguments and working directory out of the public Browser."""

    browser: Browser
    argv: tuple[str, ...]
    cwd: str | None = None


def browsers() -> Iterator[Browser]:
    for command in commands():
        yield command.browser


def _desktop_files() -> Iterator[str]:
    for directory in map(os.path.expanduser, XDG_DATA_LOCATIONS):
        if os.path.isabs(directory):
            yield from glob.iglob(os.path.join(directory, "*.desktop"))


def commands(selected_file: str | None = None) -> Iterator[_BrowserCommand]:
    if sys.platform != "linux":
        return
    versions = {}
    files = (selected_file,) if selected_file is not None else _desktop_files()
    for path in files:
        command = _command_from_desktop_file(path, selected=selected_file is not None)
        if not command:
            continue
        browser, argv, cwd = command
        # Desktop entries can share a command but have different display names.
        key = browser["browser_type"], argv, cwd
        if key not in versions:
            versions[key] = _get_version(argv, cwd)
        browser["version"] = versions[key]
        yield command


def get_default() -> Browser | None:
    """Resolve the selected desktop ID without probing unrelated browsers."""
    for command in (
        ["xdg-settings", "get", "default-web-browser"],
        ["xdg-mime", "query", "default", "x-scheme-handler/https"],
        ["xdg-mime", "query", "default", "x-scheme-handler/http"],
    ):
        try:
            desktop_id = subprocess.check_output(command, stderr=subprocess.DEVNULL, text=True, timeout=5).strip()
        except (OSError, subprocess.SubprocessError, UnicodeError):
            continue
        if re.fullmatch(r"[^/\x00\r\n]+\.desktop", desktop_id):
            break
    else:
        return None

    home = os.environ.get("XDG_DATA_HOME", "")
    if not os.path.isabs(home):
        home = os.path.expanduser("~/.local/share")
    dirs = (os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(os.pathsep)
    locations = [Path(d) / "applications" for d in (home, *dirs)]
    locations.extend(Path(os.path.expanduser(d)) for d in _EXTRA_APPLICATION_DIRS)
    for location in dict.fromkeys(locations):
        if not location.is_absolute():
            continue
        # A subdirectory separator becomes a hyphen in the desktop ID.
        for path in location.rglob("*.desktop"):
            if str(path.relative_to(location)).replace(os.sep, "-") == desktop_id and path.is_file():
                # The first matching entry takes precedence, even when hidden.
                selected = next(commands(str(path)), None)
                return selected.browser if selected else None
    return None


def _command_from_desktop_file(desktop_file: str, *, selected: bool) -> _BrowserCommand | None:
    config = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        config.read(desktop_file, encoding="utf-8")
        entry = config["Desktop Entry"]
        if entry.getboolean("Hidden", False) or entry.get("Type", "Application") != "Application":
            return None
        if (
            not selected
            and "WebBrowser" not in entry.get("Categories", "").split(";")
            and entry.get("GenericName") != "Web Browser"
        ):
            return None

        display_name = entry["Name"]
        browser_type = LINUX_DESKTOP_BROWSER_NAMES.get(display_name)
        if not browser_type:
            return None

        cwd = entry.get("Path") or None
        if cwd and not (os.path.isdir(cwd) and os.access(cwd, os.X_OK)):
            return None

        executable_path: str | None
        argv: tuple[str, ...]
        if flatpak_name := entry.get("X-Flatpak"):
            if os.path.basename(flatpak_name) != flatpak_name:
                return None
            for path in (desktop_file, os.path.realpath(desktop_file)):
                wrapper = Path(path).parent.parent.parent / "bin" / flatpak_name
                if wrapper.is_file() and os.access(wrapper, os.X_OK):
                    executable_path = str(wrapper)
                    argv = (executable_path,)
                    break
            else:
                return None
        else:
            # TryExec checks availability. Exec identifies the program to run.
            check = entry.get("TryExec", "")
            if check.startswith('"'):
                [check] = shlex.split(check)
            if check and not _find_executable(check):
                return None

            program, *args = shlex.split(entry["Exec"])
            if program.startswith(("-", "%")):
                return None
            executable_path = _find_executable(program, cwd)
            if not executable_path:
                return None
            if os.path.basename(program) == "env":
                command = _env_command(executable_path, args, desktop_file, display_name, cwd)
                if not command:
                    return None
                executable_path, argv = command
            else:
                argv = (executable_path,)
    except (configparser.Error, getopt.GetoptError, KeyError, ValueError):
        return None

    browser = Browser(browser_type=browser_type, path=executable_path, display_name=display_name, version="")
    return _BrowserCommand(browser, argv, cwd)


def _env_command(
    env: str, args: list[str], desktop_file: str, display_name: str, cwd: str | None
) -> tuple[str, tuple[str, ...]] | None:
    # Expand static fields once after tokenization, preserving spaces in names and paths.
    fields = {"%k": desktop_file, "%c": display_name, "%%": "%"}
    words = []
    for arg in args:
        if arg in ("%u", "%U", "%f", "%F"):
            break
        if "\x00" in arg:
            return None
        words.append(re.sub(r"%[%kc]", lambda match: fields[match[0]], arg))

    options, operands = getopt.getopt(words, "iu:C:a:", ["ignore-environment", "unset=", "chdir=", "argv0="])
    search_path = os.environ.get("PATH", os.defpath)
    chdir = None
    for option, value in options:
        if option in ("-i", "--ignore-environment"):
            search_path = os.defpath
        elif option in ("-u", "--unset"):
            if not value or "=" in value:
                return None
            if value == "PATH":
                search_path = os.defpath
        elif option in ("-C", "--chdir"):
            chdir = value

    # Adjust lookup only. env applies the last -C itself when running the command.
    if chdir is not None:
        cwd = os.path.join(cwd or "", chdir)
        if not chdir or not os.path.isdir(cwd) or not os.access(cwd, os.X_OK):
            return None

    i = len(words) - len(operands)
    if i < len(words) and words[i] == "-":
        search_path = os.defpath
        i += 1
    while i < len(words) and "=" in words[i]:
        name, _, value = words[i].partition("=")
        if not name or name.startswith("-"):
            return None
        if name == "PATH":
            search_path = value
        i += 1
    if i == len(words) or words[i].startswith("-") or os.path.basename(words[i]) == "env":
        return None
    program = _find_executable(words[i], cwd, search_path)
    if not program:
        return None
    # Pin the selected file so env cannot fall back to another browser in PATH.
    if "=" not in program:
        words[i] = program
    elif os.sep not in words[i] and os.pathsep in search_path:
        # env treats paths containing '=' as assignments. A bare name must be unambiguous.
        return None
    return program, (env, *words[: i + 1])


def _find_executable(program: str, cwd: str | None = None, path: str | None = None) -> str | None:
    if not program or os.path.basename(program) in IGNORE_LIST:
        return None
    if path is None:
        path = os.environ.get("PATH", os.defpath)
    directories = [""] if os.sep in program else path.split(os.pathsep)
    for directory in directories:
        candidate = os.path.join(cwd or "", directory, program)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            # Preserve symlink/.. semantics when making the reported path absolute.
            return str(Path(candidate).absolute())
    return None


def _get_version(argv: tuple[str, ...], cwd: str | None) -> str:
    try:
        result = subprocess.run([*argv, "--version"], cwd=cwd, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        return ""

    if result.returncode:
        return ""
    version = result.stdout.strip()
    match = VERSION_PATTERN.search(version)
    return match[0] if match else version
