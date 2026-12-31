from typing import Literal, TypedDict

BrowserEngine = Literal["chromium", "gecko", "webkit", "unknown"]


class Browser(TypedDict):
    browser_type: str
    path: str
    display_name: str
    version: str
    engine: BrowserEngine


def _get_engine(browser_type: str) -> BrowserEngine:
    """Classify a registered browser key without starting the browser."""
    # Release channels such as chrome-beta and firefox-nightly share an engine.
    family = browser_type.partition("-")[0]
    if family in {"brave", "chrome", "msedge", "opera"} or browser_type in {
        "chromium",
        "epic",
        "falkon",
        "konqueror",
        "ungoogled-chromium",
        "vivaldi",
        "yandex",
    }:
        return "chromium"
    if family == "firefox" or browser_type in {"floorp", "librewolf", "midori", "waterfox", "zen"}:
        return "gecko"
    if family == "safari" or browser_type == "duckduckgo":
        return "webkit"
    return "unknown"
