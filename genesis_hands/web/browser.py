"""Playwright transport. Browser access is limited to one loopback document."""

from pathlib import Path
from tempfile import TemporaryDirectory
import re

from . import _DraftProvider, _PREFIX, _state


class PlaywrightDraftProvider(_DraftProvider):
    name = "web-playwright-draft"

    def __init__(self, origin, *, chromium):
        super().__init__(origin)
        if type(chromium) is not str or not Path(chromium).is_absolute():
            raise ValueError("Select a trusted absolute Chromium executable")
        self._chromium = chromium

    def _observe(self, expected, proposed):
        status, headers, source = self._request("GET", "/ui")
        if status != 200 or headers.get_content_type() != "text/html":
            raise ValueError("Fixture form unavailable")
        try:
            from playwright.sync_api import Error, sync_playwright
        except ImportError:
            raise ValueError("Playwright is unavailable") from None
        try:
            with TemporaryDirectory(prefix="hands-browser-") as home, sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    executable_path=self._chromium, headless=True, timeout=5000,
                    env={"HOME": home, "TMPDIR": home, "PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                    args=["--disable-background-networking", "--no-proxy-server",
                          "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"],
                )
                try:
                    context = browser.new_context(service_workers="block", accept_downloads=False)
                    try:
                        return self._form(context, source, expected, proposed)
                    finally:
                        context.close()
                finally:
                    browser.close()
        except (Error, ValueError):
            raise ValueError("Fixture form could not be verified") from None

    def _form(self, context, source, expected, proposed):
        url = self._origin + _PREFIX + "/ui"
        first = True

        def route_document(route):
            nonlocal first
            request = route.request
            if first and request.method == "GET" and request.url == url and request.is_navigation_request():
                first = False
                policy = "default-src 'none'; script-src 'unsafe-inline'; form-action 'none'; base-uri 'none'"
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=source,
                              headers={"Content-Security-Policy": policy})
            else:
                route.abort()

        context.route("**/*", route_document)
        context.route_web_socket(re.compile(r".*"), lambda connection: connection.close())
        tab = context.new_page()
        tab.set_default_timeout(4000)
        tab.goto(url, wait_until="domcontentloaded")
        offer = tab.locator("main#offer")
        field = offer.get_by_label("Price (USD)", exact=True)
        amount = field.input_value()
        state = _state({"fixture": offer.get_attribute("data-fixture"),
                        "revision": offer.get_attribute("data-revision"),
                        "instance": offer.get_attribute("data-instance"),
                        "unit": offer.get_attribute("data-unit"),
                        "price": int(amount) if amount.isascii() and amount.isdecimal() else None})
        self._require_revision(state, expected)
        field.fill(str(proposed))
        if field.input_value() != str(proposed):
            raise ValueError("The draft control did not keep the proposed price")
        return state
