import configparser
import glob
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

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


def browsers() -> Iterator[Browser]:
    if sys.platform != "linux":
        return
    for application_dir in XDG_DATA_LOCATIONS:
        for desktop_file in glob.glob(os.path.join(os.path.expanduser(application_dir), "*.desktop")):
            if browser := _browser_from_desktop_file(desktop_file):
                yield browser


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
                return _browser_from_desktop_file(str(path), selected=True)
    return None


def _browser_from_desktop_file(desktop_file: str, *, selected: bool = False) -> Browser | None:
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

        executable_path: str | None
        if flatpak_name := entry.get("X-Flatpak"):
            if os.path.basename(flatpak_name) != flatpak_name:
                return None
            for path in (desktop_file, os.path.realpath(desktop_file)):
                wrapper = Path(path).parent.parent.parent / "bin" / flatpak_name
                if wrapper.is_file() and os.access(wrapper, os.X_OK):
                    executable_path = str(wrapper)
                    break
            else:
                return None
        else:
            # TryExec checks availability. Exec identifies the program to run.
            check = entry.get("TryExec", "")
            if check.startswith('"'):
                [check] = shlex.split(check)
            if check and not shutil.which(check):
                return None

            args = iter(shlex.split(entry["Exec"]))
            program = next(args, "")
            if os.path.basename(program) == "env":
                # Snap entries commonly start with env BAMF_DESKTOP_FILE_HINT=...
                if not shutil.which(program):
                    return None
                program = next((arg for arg in args if "=" not in arg or arg.startswith("-")), "")
            if not program or program.startswith(("-", "%")) or os.path.basename(program) in (*IGNORE_LIST, "env"):
                return None
            executable_path = shutil.which(program)
            if not executable_path:
                return None
    except (configparser.Error, KeyError, ValueError):
        return None

    version = ""
    try:
        result = subprocess.run([executable_path, "--version"], capture_output=True, text=True, timeout=5)
        if result.returncode == 0:
            version = result.stdout.strip()
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        pass
    if match := VERSION_PATTERN.search(version):
        version = match[0]

    return Browser(browser_type=browser_type, path=executable_path, display_name=display_name, version=version)
