"""Launch a browser for the cloud run (headless Chromium) or the local run (your
own Chrome with a persistent profile, so logins stick and the IP is yours)."""
from __future__ import annotations

import os
from pathlib import Path

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")


def launch(pw, where: str = "cloud", headless: bool | None = None):
    """Returns (browser_or_context, context). Close the first one when done."""
    args = ["--disable-blink-features=AutomationControlled", "--no-sandbox", "--disable-dev-shm-usage"]
    if where == "local":
        profile = Path(os.environ.get("APPLY_PROFILE_DIR") or Path.home() / ".job-apply-profile")
        profile.mkdir(parents=True, exist_ok=True)
        kw = {"headless": bool(headless) if headless is not None else False, "args": args,
              "viewport": {"width": 1280, "height": 900}, "accept_downloads": True}
        channel = os.environ.get("APPLY_CHANNEL", "chrome")
        try:
            ctx = pw.chromium.launch_persistent_context(str(profile), channel=channel, **kw)
        except Exception:  # noqa: BLE001  (no Chrome installed: fall back to bundled Chromium)
            ctx = pw.chromium.launch_persistent_context(str(profile), **kw)
        return ctx, ctx
    exe = os.environ.get("APPLY_CHROMIUM")  # e.g. /opt/pw-browsers/chromium on some sandboxes
    kw = {"headless": True if headless is None else headless, "args": args}
    if exe:
        kw["executable_path"] = exe
    else:
        # APPLY_CHANNEL=chrome uses the Chrome already on the GitHub runner (no download, a real
        # Chrome fingerprint); the default is Playwright's full Chromium in new-headless mode.
        kw["channel"] = os.environ.get("APPLY_CHANNEL") or "chromium"
    try:
        browser = pw.chromium.launch(**kw)
    except Exception:  # noqa: BLE001
        kw.pop("channel", None)
        browser = pw.chromium.launch(**kw)
    ctx = browser.new_context(user_agent=UA, viewport={"width": 1280, "height": 900}, locale="en-US",
                              timezone_id="America/Toronto", accept_downloads=True)
    return browser, ctx
