from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from playwright.sync_api import sync_playwright


def origin(url: str) -> str:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None:
        raise ValueError("Use an HTTP(S) URL without credentials.")
    host = parts.hostname.encode("idna").decode()
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    default = 443 if parts.scheme == "https" else 80
    return f"{parts.scheme}://{host}" + (f":{port}" if port and port != default else "")


@dataclass(frozen=True)
class Control:
    index: int
    role: str
    name: str
    href: str
    flags: str

    @property
    def key(self):
        return self.role, self.name, self.href, self.flags


@dataclass
class Screen:
    path: str
    heading: str
    text: str
    controls: list[Control]


# Keep an index in the full DOM list for this observation only. The graph uses
# semantic descriptions. Only ordinary same-origin links get a reusable href.
SELECTOR = 'a[href], button, [role=button], input[type=submit], input[type=search], [role=searchbox]'
SNAPSHOT = r"""selector => {
    const clean = value => (value || '').replace(/\s+/g, ' ').trim();
    const visible = el => el.getClientRects().length && getComputedStyle(el).visibility === 'visible'
        && !el.closest('[inert], [aria-hidden=true]');
    const controls = [];
    for (const [index, el] of document.querySelectorAll(selector).entries()) {
        if (controls.length >= 80) break;
        if (!visible(el) || el.matches(':disabled, [aria-disabled=true]')) continue;
        const link = el.matches('a[href]');
        const search = el.matches('input[type=search], input[role=searchbox]:is([type=text],:not([type]))');
        if (el.matches('input') && !search && el.type !== 'submit') continue;
        const role = link ? 'link' : search ? 'searchbox' : 'button';
        const name = clean(el.getAttribute('aria-label') || el.innerText ||
            el.labels?.[0]?.innerText || el.placeholder || el.title ||
            (el.type === 'submit' && el.value) || el.querySelector('img')?.alt);
        if (!name) continue;
        let href = '';
        if (link) {
            if (el.origin !== location.origin || el.hasAttribute('download') ||
                (el.target && el.target !== '_self')) continue;
            if (!el.search && !el.hash && !el.hasAttribute('onclick') &&
                el.getAttribute('role') !== 'button') href = el.pathname;
        }
        const flags = ['aria-expanded','aria-pressed','aria-current','aria-selected']
            .map(a => el.hasAttribute(a) ? a + '=' + el.getAttribute(a) : '')
            .filter(Boolean).join(' ');
        controls.push({index, role, name: name.slice(0, 120), href, flags});
    }
    const heading = [...document.querySelectorAll('h1, [role=heading]')].find(visible);
    return {path: location.pathname, heading: clean(heading?.innerText || document.title).slice(0, 160),
            text: clean(document.body?.innerText).slice(0, 6000), controls};
}"""


class Browser:
    def __init__(self, page, site):
        self.page = page
        self.site = site

    def observe(self):
        if origin(self.page.url) != self.site:
            raise ValueError("Page left the starting origin.")
        snapshot = self.page.evaluate(SNAPSHOT, SELECTOR)
        snapshot["controls"] = [Control(**item) for item in snapshot["controls"]]
        return Screen(**snapshot)

    def act(self, before, kind, target, value):
        if kind == "back":
            self.page.go_back(wait_until="domcontentloaded")
        else:
            control = before.controls[target - 1]
            # Resolve the element before checking the latest snapshot so a rerender
            # detaches our handle instead of silently retargeting a different action.
            handle = self.page.locator(SELECTOR).nth(control.index).element_handle(timeout=2000)
            live = self.observe()
            if live.path != before.path or control not in live.controls:
                raise ValueError("Control changed before execution.")
            if kind == "search":
                handle.fill(value)
                handle.press("Enter")
            else:
                handle.click()
        self.page.wait_for_load_state("domcontentloaded")
        # Allow short client-side transitions to settle, including same-URL updates.
        previous = self.observe()
        for _ in range(6):
            self.page.wait_for_timeout(100)
            current = self.observe()
            if current == previous and current != before:
                break
            previous = current
        return current


@contextmanager
def open_browser(url, headed=False, fixture=None):
    site = origin(url)
    with sync_playwright() as playwright:
        chromium = playwright.chromium
        options = {}
        if not Path(chromium.executable_path).exists():
            options["channel"] = "chrome"
        browser = chromium.launch(headless=not headed, **options)
        try:
            context = browser.new_context(accept_downloads=False, service_workers="block")
            context.set_default_timeout(5000)
            context.set_default_navigation_timeout(15000)

            def intercept(route):
                request = route.request
                if request.method not in ("GET", "HEAD"):
                    return route.abort()
                if request.is_navigation_request() and origin(request.url) != site:
                    return route.abort()
                if fixture:
                    if origin(request.url) != site:
                        return route.abort()
                    return fixture(route)
                return route.continue_()

            context.route("**/*", intercept)
            page = context.new_page()
            page.on("popup", lambda popup: popup.close())
            page.goto(url, wait_until="domcontentloaded")
            yield Browser(page, site)
        finally:
            browser.close()
