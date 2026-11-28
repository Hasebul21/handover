"""Display faults found on the page at 1280 by 720: the header after a stop."""

import re

from support.workspace import REPO

CSS = (REPO / "src" / "handover" / "web" / "static" / "portal.css").read_text()


def rules_for(selector: str) -> list[str]:
    return re.findall(rf"(?m)^{re.escape(selector)}\s*\{{([^}}]*)\}}", CSS)


def test_the_header_wraps_instead_of_cutting_off_its_items():
    wrap = [r for r in rules_for(".topbar") if "flex-wrap" in r]
    assert wrap and "flex-wrap: wrap" in wrap[-1], "the last .topbar rule must let the header wrap"
    assert "nowrap" not in wrap[-1]


def test_a_header_item_is_never_clipped_with_an_ellipsis():
    items = " ".join(rules_for(".topbar .meta-item") + rules_for(".meta-item"))
    assert "overflow: hidden" not in items and "text-overflow" not in items


def test_the_header_items_keep_their_full_text():
    items = " ".join(rules_for(".topbar > *") + rules_for(".topbar .meta-item"))
    assert "flex-shrink: 1" not in items
