"""An offline storefront served directly through Playwright's request interception."""

from urllib.parse import urlsplit

from .planner import Decision


SITE = "https://shop.familiar.test"
GOAL = "Find the standard delivery time."
EXPECT = "Standard delivery takes 3–5 business days."


def storefront(changed=False):
    pages = {
        "/": ("Oak Street Supply", "Outdoor essentials", [
            ("/shop", "Shop"), ("/help", "Help center")]),
        "/help": ("Help center", "Browse by topic", [
            ("/orders", "Orders"), ("/returns", "Returns")]),
        "/orders": ("Orders", "Manage an existing order", [
            ("/delivery", "Delivery information")]),
        "/delivery": ("Delivery", EXPECT, []),
        "/shop": ("Shop", "Backpacks and tents", []),
        "/returns": ("Returns", "Returns accepted within 30 days.", []),
    }
    if changed:
        pages["/orders"] = ("Order guides", "Choose a topic", [
            ("/shipping", "Shipping options")])
        pages["/shipping"] = ("Shipping options", "Domestic shipping", [
            ("/delivery", "Delivery information")])

    def serve(route):
        path = urlsplit(route.request.url).path
        if path not in pages:
            return route.fulfill(status=404, body="Missing page")
        heading, text, links = pages[path]
        menu = "".join(f'<p><a href="{url}">{label}</a></p>' for url, label in links)
        route.fulfill(content_type="text/html; charset=utf-8", body=f"""
            <!doctype html><html lang="en"><meta charset="utf-8"><title>{heading}</title>
            <style>body {{margin:12vh auto; max-width:36em; font:20px/1.5 system-ui;
            color:#233d36; background:#fbfaf5}} a {{color:#126353}}</style>
            <main><h1>{heading}</h1><p>{text}</p>{menu}</main></html>
        """)

    return serve


class DemoPlanner:
    """A deterministic policy for the delivery task, with zero API calls."""

    def decide(self, observation):
        for item in observation["controls"]:
            if item["name"] in ("Help center", "Orders", "Shipping options", "Delivery information"):
                return Decision(kind="click", target=item["id"], value="", evidence=""), 0, 0
        return Decision(kind="stop", target=0, value="No delivery link found.", evidence=""), 0, 0
