"""ARCHITECTURE.md: one Mermaid flowchart, and one short paragraph per part with its module.

The page is read by a judge in a few minutes, so it must hold one diagram, and each part
under it must say what it does, why it is built that way and which module holds it. Every
module path on the page must exist.
"""

import re

from support.workspace import REPO

PAGE = REPO / "ARCHITECTURE.md"
PARTS = [
    "Intake",
    "Router",
    "Feature handlers",
    "Dispatcher",
    "Hooks",
    "Tools and sandbox",
    "Trace",
    "Reply",
    "Kill switch",
    "Portal",
]
DIAGRAM_WORDS = [
    "email",
    "chat",
    "router",
    "feature handler",
    "hooks",
    "tools",
    "trace",
    "reply",
    "kill switch",
    "portal",
]
MAX_WORDS = 110


def text() -> str:
    return PAGE.read_text(encoding="utf-8")


def diagram() -> str:
    blocks = re.findall(r"^```mermaid\n(.*?)^```", text(), re.M | re.S)
    assert len(blocks) == 1, f"expected one Mermaid block, found {len(blocks)}"
    return blocks[0]


def sections() -> dict[str, str]:
    parts = re.split(r"^### ", text(), flags=re.M)[1:]
    return {p.split("\n", 1)[0].strip(): p.split("\n", 1)[1].strip() for p in parts}


def test_the_page_exists_and_holds_exactly_one_diagram_and_it_is_a_flowchart():
    assert PAGE.is_file()
    assert diagram().lstrip().startswith("flowchart")
    assert text().count("```") % 2 == 0


def test_the_diagram_shows_each_part_of_the_path_from_a_request_to_its_reply():
    body = diagram().lower()
    for word in DIAGRAM_WORDS:
        assert word in body, f"the diagram does not show: {word}"


ARROW = re.compile(r"\s*(?:-->|-\.->|---|==>)\s*(?:\|[^|]*\|\s*)?")


def test_every_edge_of_the_diagram_joins_two_declared_nodes():
    body = re.sub(r'"[^"]*"', '""', diagram())  # labels may hold any text
    declared = set(re.findall(r"\b([A-Za-z]\w*)(?=\s*[\[\(\{])", body))
    used = set()
    edges = 0
    for line in body.splitlines():
        parts = ARROW.split(line.strip())
        if len(parts) < 2:
            continue
        edges += len(parts) - 1
        used |= {m.group(0) for p in parts if (m := re.match(r"[A-Za-z]\w*", p))}
    assert edges >= 10, "the diagram should hold the whole path"
    assert used <= declared, f"edges use nodes that are never declared: {sorted(used - declared)}"


def test_the_diagram_brackets_and_quotes_balance():
    body = diagram()
    for open_, close in ("[]", "()", "{}"):
        assert body.count(open_) == body.count(close), (open_, close)
    assert body.count('"') % 2 == 0


def test_there_is_one_section_per_part_in_the_order_of_the_path():
    assert list(sections()) == PARTS


def test_each_part_is_one_short_paragraph():
    for name, body in sections().items():
        assert "\n\n" not in body, f"{name}: one paragraph, not several"
        assert len(body.split()) <= MAX_WORDS, f"{name}: {len(body.split())} words"
        assert len(body.split()) >= 30, f"{name}: too thin"


def test_each_part_says_what_it_does_why_and_which_module_holds_it():
    for name, body in sections().items():
        assert "Why:" in body, f"{name}: no 'Why:'"
        assert "Module:" in body or "Modules:" in body, f"{name}: no 'Module:'"
        assert re.search(r"\]\(src/handover/[^)]+\)", body), f"{name}: no module link"


def test_every_link_on_the_page_points_at_a_file_or_folder_that_exists():
    links = [link for link in re.findall(r"\]\(([^)#]+)\)", text()) if "://" not in link]
    assert len(links) >= len(PARTS)
    missing = [link for link in links if not (REPO / link).exists()]
    assert not missing, missing


def test_every_static_path_written_in_code_font_or_the_diagram_exists():
    cited = set(re.findall(r"`((?:src|rules|tests|tour|config)/[\w/.\-]*)`", text()))
    cited |= set(re.findall(r"\b((?:src/handover)/[\w/.\-]*\w)", diagram()))
    assert len(cited) >= len(PARTS)
    missing = sorted(p for p in cited if not (REPO / p.rstrip("/")).exists())
    assert not missing, missing


def test_the_modules_named_for_the_main_path_are_the_ones_that_hold_it():
    wanted = {
        "Intake": ["src/handover/agent/loop.py", "src/handover/mailbox/inbox.py"],
        "Router": ["src/handover/router/router.py"],
        "Dispatcher": ["src/handover/runtime/dispatcher.py"],
        "Hooks": ["src/handover/policy/hooks.py"],
        "Trace": ["src/handover/runtime/trace.py"],
        "Reply": ["src/handover/agent/templates.py", "src/handover/mailbox/outbox.py"],
        "Kill switch": ["src/handover/runtime/stopfile.py"],
        "Portal": ["src/handover/web/app.py"],
    }
    for part, modules in wanted.items():
        body = sections()[part]
        for module in modules:
            assert module in body, f"{part} does not name {module}"
