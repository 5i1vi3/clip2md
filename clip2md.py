#!/usr/bin/env python3
"""clip2md — Offline HTML/Rich-Text-to-Markdown converter for macOS.

Converts clipboard HTML (from Gemini, Claude, Perplexity, GitHub, Google Docs, etc.)
into clean standard Markdown while preserving inline/block LaTeX without the
duplicated KaTeX/MathJax rendering bug (e.g. "Wnet,cycleWnet,cycle").

Zero external dependencies — runs on built-in macOS Python 3.
"""

from __future__ import annotations

import argparse
import html
import re
import subprocess
import sys
import urllib.parse
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple


# ---------------------------------------------------------------------------
# macOS Clipboard Helpers
# ---------------------------------------------------------------------------

_HEX_DATA_RE = re.compile(r"«data HTML([0-9A-Fa-f]+)»")


def get_clipboard_html() -> Optional[str]:
    """Read public.html from the macOS pasteboard using osascript (zero deps)."""
    try:
        proc = subprocess.run(
            ["osascript", "-e", "the clipboard as «class HTML»"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 or not proc.stdout:
        return None
    match = _HEX_DATA_RE.search(proc.stdout.strip())
    if not match:
        return None
    try:
        raw = bytes.fromhex(match.group(1))
        return raw.decode("utf-8", errors="replace")
    except ValueError:
        return None


def get_clipboard_text() -> str:
    """Read plain text from the macOS pasteboard."""
    try:
        proc = subprocess.run(
            ["pbpaste"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        return proc.stdout if proc.returncode == 0 else ""
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""


def set_clipboard_text(text: str) -> bool:
    """Write UTF-8 text to the macOS pasteboard."""
    try:
        proc = subprocess.run(
            ["pbcopy"],
            input=text,
            text=True,
            timeout=5,
        )
        return proc.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def trigger_paste() -> None:
    """Simulate Cmd+V in the frontmost application via System Events."""
    subprocess.run(
        [
            "osascript",
            "-e",
            'tell application "System Events" to keystroke "v" using command down',
        ],
        capture_output=True,
        timeout=5,
    )


def trigger_copy() -> None:
    """Simulate Cmd+C in the frontmost application via System Events."""
    subprocess.run(
        [
            "osascript",
            "-e",
            'tell application "System Events" to keystroke "c" using command down',
        ],
        capture_output=True,
        timeout=5,
    )


# ---------------------------------------------------------------------------
# Lightweight DOM Tree (stdlib only)
# ---------------------------------------------------------------------------

VOID_TAGS = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}


class Node:
    __slots__ = ("tag", "attrs", "children", "text", "parent")

    def __init__(
        self,
        tag: Optional[str],
        attrs: Optional[Dict[str, str]] = None,
        text: str = "",
        parent: Optional["Node"] = None,
    ) -> None:
        self.tag = tag
        self.attrs = attrs or {}
        self.children: List[Node] = []
        self.text = text
        self.parent = parent

    def attr(self, name: str, default: str = "") -> str:
        return self.attrs.get(name, default)

    def classes(self) -> set[str]:
        return set(self.attr("class").split())

    def inner_text(self) -> str:
        if self.tag is None:
            return self.text
        return "".join(c.inner_text() for c in self.children)

    def find_first(self, predicate) -> Optional["Node"]:
        if predicate(self):
            return self
        for child in self.children:
            hit = child.find_first(predicate)
            if hit is not None:
                return hit
        return None


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("root")
        self.stack: List[Node] = [self.root]

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        attr_dict = {k.lower(): (v if v is not None else "") for k, v in attrs}
        node = Node(tag, attr_dict, parent=self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in VOID_TAGS:
            self.stack.append(node)

    def handle_startendtag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        tag = tag.lower()
        attr_dict = {k.lower(): (v if v is not None else "") for k, v in attrs}
        node = Node(tag, attr_dict, parent=self.stack[-1])
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                self.stack = self.stack[:i]
                break

    def handle_data(self, data: str) -> None:
        if data:
            self.stack[-1].children.append(Node(None, text=data, parent=self.stack[-1]))


def parse_html(raw_html: str) -> Node:
    builder = _TreeBuilder()
    builder.feed(raw_html)
    builder.close()
    return builder.root


# ---------------------------------------------------------------------------
# Math / Code / Style Helpers
# ---------------------------------------------------------------------------

_TEX_ENCODINGS = {"application/x-tex", "application/x-latex", "text/x-latex"}
_LANG_CLASS_RE = re.compile(r"(?:^|\s)(?:language|lang)-([a-zA-Z0-9_+#.-]+)")
_GH_HIGHLIGHT_RE = re.compile(r"(?:^|\s)highlight-source-([a-zA-Z0-9_+#.-]+)")
_GOOGLE_REDIRECT_RE = re.compile(r"^https?://(?:www\.)?google\.[a-z.]+/url\?", re.I)


def _clean_tex(tex: str) -> str:
    tex = html.unescape(tex).strip()
    # Collapse accidental carriage returns
    tex = tex.replace("\r\n", "\n").replace("\r", "\n")
    return tex


def _format_math(tex: str, display: bool) -> str:
    tex = _clean_tex(tex)
    if not tex:
        return ""
    if display:
        return f"\n\n$$\n{tex}\n$$\n\n"
    # Single-line inline math: collapse stray newlines inside inline TeX
    single = re.sub(r"\s*\n\s*", " ", tex).strip()
    return f"${single}$"


def _find_tex_annotation(node: Node) -> Optional[str]:
    hit = node.find_first(
        lambda n: n.tag == "annotation"
        and n.attr("encoding").lower() in _TEX_ENCODINGS
    )
    if hit is not None:
        return hit.inner_text()
    return None


def _is_display_math(node: Node) -> bool:
    cls = node.classes()
    if "katex-display" in cls or "math-block" in cls or "math-display" in cls:
        return True
    if node.attr("display").lower() in ("block", "true"):
        return True
    if node.tag == "div" and ("math" in cls or node.attr("data-math")):
        return True
    # Check immediate parent for katex-display
    p = node.parent
    while p is not None and p.tag != "root":
        if "katex-display" in p.classes() or "math-block" in p.classes():
            return True
        if p.tag in ("p", "li", "td", "th", "blockquote", "body"):
            break
        p = p.parent
    return False


def _detect_code_language(pre_node: Node, code_node: Optional[Node]) -> str:
    candidates = []
    if code_node is not None:
        candidates.append(code_node.attr("data-language") or code_node.attr("data-lang"))
        m = _LANG_CLASS_RE.search(code_node.attr("class"))
        if m:
            candidates.append(m.group(1))
        if "mermaid" in code_node.classes():
            return "mermaid"

    candidates.append(pre_node.attr("data-language") or pre_node.attr("data-lang"))
    m = _LANG_CLASS_RE.search(pre_node.attr("class"))
    if m:
        candidates.append(m.group(1))
    if "mermaid" in pre_node.classes():
        return "mermaid"

    # GitHub wraps code blocks in <div class="highlight highlight-source-python">
    p = pre_node.parent
    for _ in range(3):
        if p is None:
            break
        m = _GH_HIGHLIGHT_RE.search(p.attr("class"))
        if m:
            candidates.append(m.group(1))
            break
        dl = p.attr("data-language") or p.attr("data-lang")
        if dl:
            candidates.append(dl)
            break
        if "mermaid" in p.classes():
            return "mermaid"
        p = p.parent

    for lang in candidates:
        if lang:
            return lang.strip().lower()
    return ""


def _unwrap_google_redirect(href: str) -> str:
    if _GOOGLE_REDIRECT_RE.match(href):
        parsed = urllib.parse.urlparse(href)
        qs = urllib.parse.parse_qs(parsed.query)
        target = qs.get("q") or qs.get("url")
        if target:
            return target[0]
    return href


def _style_flags(style: str) -> Tuple[bool, bool, bool]:
    """Return (is_bold, is_italic, is_strike) from inline CSS."""
    s = style.lower()
    is_bold = bool(re.search(r"font-weight\s*:\s*(?:bold|bolder|[6-9]00)", s))
    is_italic = bool(re.search(r"font-style\s*:\s*(?:italic|oblique)", s))
    is_strike = bool(re.search(r"text-decoration(?:-line)?\s*:[^;]*line-through", s))
    return is_bold, is_italic, is_strike


def _wrap_inline_code(text: str) -> str:
    if not text:
        return ""
    max_ticks = max((len(m.group(0)) for m in re.finditer(r"`+", text)), default=0)
    fence = "`" * (max_ticks + 1)
    if text.startswith("`") or text.endswith("`"):
        return f"{fence} {text} {fence}"
    return f"{fence}{text}{fence}"


def _wrap_emphasis(text: str, marker: str) -> str:
    if not text or not text.strip():
        return text
    leading = text[: len(text) - len(text.lstrip())]
    trailing = text[len(text.rstrip()) :]
    core = text.strip()
    return f"{leading}{marker}{core}{marker}{trailing}"


def _escape_table_cell(text: str) -> str:
    text = re.sub(r"\s*\n\s*", " ", text).strip()
    return text.replace("|", "\\|")


# ---------------------------------------------------------------------------
# HTML -> Markdown Converter
# ---------------------------------------------------------------------------

def _render_children(node: Node, list_depth: int = 0) -> str:
    return "".join(_render_node(c, list_depth=list_depth) for c in node.children)


def _render_list(node: Node, ordered: bool, list_depth: int) -> str:
    items: List[str] = []
    start = 1
    if ordered:
        raw_start = node.attr("start")
        if raw_start.isdigit():
            start = int(raw_start)
    idx = start
    for child in node.children:
        if child.tag != "li":
            continue
        marker = f"{idx}." if ordered else "-"
        content = _render_children(child, list_depth=list_depth + 1).strip()
        # Normalize nested lines so they stay indented under the list item
        lines = content.splitlines()
        if not lines:
            items.append(f"{marker} ")
        else:
            first = f"{marker} {lines[0]}"
            rest = []
            pad = " " * (len(marker) + 1)
            for line in lines[1:]:
                if line.strip():
                    rest.append(f"{pad}{line}")
                else:
                    rest.append("")
            items.append("\n".join([first] + rest))
        idx += 1

    body = "\n".join(items)
    if list_depth == 0:
        return f"\n\n{body}\n\n"
    return f"\n{body}"


def _render_table(node: Node) -> str:
    rows: List[Tuple[bool, List[str]]] = []

    def collect_rows(el: Node, in_thead: bool = False) -> None:
        for child in el.children:
            if child.tag == "thead":
                collect_rows(child, in_thead=True)
            elif child.tag in ("tbody", "tfoot"):
                collect_rows(child, in_thead=False)
            elif child.tag == "tr":
                cells = []
                is_header = in_thead
                for cell in child.children:
                    if cell.tag in ("th", "td"):
                        if cell.tag == "th":
                            is_header = True
                        cells.append(_escape_table_cell(_render_children(cell)))
                if cells:
                    rows.append((is_header, cells))

    collect_rows(node)
    if not rows:
        return ""

    ncols = max(len(r[1]) for r in rows)
    norm_rows = [(h, r + [""] * (ncols - len(r))) for h, r in rows]

    header_row = norm_rows[0][1]
    sep_row = ["---"] * ncols
    body_rows = [r for _, r in norm_rows[1:]]

    lines = [
        "| " + " | ".join(header_row) + " |",
        "| " + " | ".join(sep_row) + " |",
    ]
    for br in body_rows:
        lines.append("| " + " | ".join(br) + " |")
    return "\n\n" + "\n".join(lines) + "\n\n"


def _render_node(node: Node, list_depth: int = 0) -> str:
    # Text node
    if node.tag is None:
        # Collapse ASCII whitespace (except inside <pre>, which is handled in pre branch)
        text = node.text.replace("\u00a0", " ")
        text = re.sub(r"[ \t\r\n]+", " ", text)
        return text

    tag = node.tag
    cls = node.classes()

    # Completely ignored tags
    if tag in ("style", "noscript", "head", "title", "meta", "link", "svg", "button"):
        return ""

    # MathJax v2 <script type="math/tex">
    if tag == "script":
        stype = node.attr("type").lower()
        if stype.startswith("math/tex"):
            display = "mode=display" in stype
            return _format_math(node.inner_text(), display=display)
        return ""

    # Skip KaTeX visual duplicate layer outright
    if "katex-html" in cls or "mjx-assistive-mml" in cls:
        # Check if mjx-assistive-mml has a TeX annotation before discarding
        if "mjx-assistive-mml" in cls:
            tex = _find_tex_annotation(node)
            if tex:
                return _format_math(tex, display=_is_display_math(node))
        return ""

    # Explicit LaTeX attributes used by Gemini / Perplexity / Claude web apps
    for attr_name in ("data-math", "data-latex", "data-tex"):
        raw_math = node.attr(attr_name)
        if raw_math:
            return _format_math(raw_math, display=_is_display_math(node))

    # KaTeX / MathJax / MathML containers
    if "katex-display" in cls:
        tex = _find_tex_annotation(node)
        if tex:
            return _format_math(tex, display=True)
    if "katex" in cls or "katex-mathml" in cls or tag in ("mjx-container", "math"):
        tex = _find_tex_annotation(node)
        if tex:
            return _format_math(tex, display=_is_display_math(node))
        # Fallback for bare <math> with no TeX annotation: render plain inner text once
        if tag == "math":
            return _format_math(node.inner_text(), display=_is_display_math(node))

    # Mermaid container div without <pre>
    if tag == "div" and "mermaid" in cls:
        raw = node.inner_text().strip("\n")
        return f"\n\n```mermaid\n{raw}\n```\n\n"

    # Fenced code blocks
    if tag == "pre":
        code_child = node.find_first(lambda n: n.tag == "code")
        lang = _detect_code_language(node, code_child)
        source_node = code_child if code_child is not None else node
        code_text = source_node.inner_text().replace("\r\n", "\n").replace("\r", "\n")
        # Strip trailing single newline added by browsers
        if code_text.endswith("\n"):
            code_text = code_text[:-1]
        # Avoid backtick collision if code contains ```
        max_fence = max((len(m.group(0)) for m in re.finditer(r"`{3,}", code_text)), default=0)
        fence = "`" * max(3, max_fence + 1)
        return f"\n\n{fence}{lang}\n{code_text}\n{fence}\n\n"

    # Inline code
    if tag == "code":
        return _wrap_inline_code(node.inner_text())

    # Line break & horizontal rule
    if tag == "br":
        return "\n"
    if tag == "hr":
        return "\n\n---\n\n"

    # Headings
    if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
        level = int(tag[1])
        text = _render_children(node, list_depth=list_depth).strip()
        if not text:
            return ""
        return f"\n\n{'#' * level} {text}\n\n"

    # Inline formatting
    if tag in ("strong", "b"):
        return _wrap_emphasis(_render_children(node, list_depth=list_depth), "**")
    if tag in ("em", "i"):
        return _wrap_emphasis(_render_children(node, list_depth=list_depth), "*")
    if tag in ("del", "s", "strike"):
        return _wrap_emphasis(_render_children(node, list_depth=list_depth), "~~")

    # Links
    if tag == "a":
        href = _unwrap_google_redirect(node.attr("href").strip())
        label = _render_children(node, list_depth=list_depth).strip()
        if not href:
            return label
        if not label:
            return href
        return f"[{label}]({href})"

    # Images
    if tag == "img":
        src = node.attr("src").strip()
        alt = node.attr("alt").strip()
        if not src:
            return alt
        return f"![{alt}]({src})"

    # Lists
    if tag == "ul":
        return _render_list(node, ordered=False, list_depth=list_depth)
    if tag == "ol":
        return _render_list(node, ordered=True, list_depth=list_depth)

    # Blockquotes
    if tag == "blockquote":
        inner = _render_children(node, list_depth=list_depth).strip()
        if not inner:
            return ""
        quoted = "\n".join(f"> {line}" if line.strip() else ">" for line in inner.splitlines())
        return f"\n\n{quoted}\n\n"

    # Tables
    if tag == "table":
        return _render_table(node)

    # Paragraphs
    if tag == "p":
        inner = _render_children(node, list_depth=list_depth).strip()
        if not inner:
            return ""
        return f"\n\n{inner}\n\n"

    # Spans / generic containers (handle Google Docs inline CSS bold/italic/strike)
    inner = _render_children(node, list_depth=list_depth)
    style = node.attr("style")
    if style and tag in ("span", "font"):
        is_bold, is_italic, is_strike = _style_flags(style)
        if is_strike:
            inner = _wrap_emphasis(inner, "~~")
        if is_italic:
            inner = _wrap_emphasis(inner, "*")
        if is_bold:
            inner = _wrap_emphasis(inner, "**")

    if tag in ("div", "section", "article", "main", "header", "footer"):
        if not inner.strip():
            return ""
        return f"\n{inner}\n"

    return inner


def html_to_markdown(raw_html: str) -> str:
    """Convert an HTML fragment or document into clean standard Markdown."""
    tree = parse_html(raw_html)
    out = _render_node(tree)
    # Clean trailing spaces per line, preserve code blocks safely
    lines = [line.rstrip() for line in out.splitlines()]
    cleaned = "\n".join(lines)
    # Collapse 3+ consecutive blank lines into 2
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def convert_clipboard_to_markdown() -> str:
    raw_html = get_clipboard_html()
    if raw_html:
        md = html_to_markdown(raw_html)
        if md:
            return md
    return get_clipboard_text().strip()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert clipboard HTML to clean Markdown with intact LaTeX."
    )
    parser.add_argument(
        "mode",
        nargs="?",
        default="stdout",
        choices=("stdout", "paste", "copy", "convert-clipboard", "stdin"),
        help=(
            "stdout: print converted clipboard Markdown; "
            "paste: convert clipboard HTML -> Markdown and Cmd+V paste; "
            "copy: Cmd+C selected content and replace clipboard with Markdown; "
            "convert-clipboard: overwrite clipboard with Markdown; "
            "stdin: read HTML from stdin and print Markdown."
        ),
    )
    args = parser.parse_args(argv)

    if args.mode == "stdin":
        raw = sys.stdin.read()
        sys.stdout.write(html_to_markdown(raw) + "\n")
        return 0

    if args.mode == "copy":
        trigger_copy()
        import time
        time.sleep(0.15)
        md = convert_clipboard_to_markdown()
        set_clipboard_text(md)
        return 0

    if args.mode == "paste":
        md = convert_clipboard_to_markdown()
        set_clipboard_text(md)
        trigger_paste()
        return 0

    if args.mode == "convert-clipboard":
        md = convert_clipboard_to_markdown()
        set_clipboard_text(md)
        return 0

    # default: stdout
    sys.stdout.write(convert_clipboard_to_markdown())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())