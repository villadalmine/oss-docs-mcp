"""Markdown / MDX / Hugo normalisation and heading-aware chunking.

Code fences are never modified: YAML/CLI snippets are the most valuable part of
infra docs and must reach the LLM byte-for-byte.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

import yaml

from oss_docs_mcp.models import Chunk

_FENCE = re.compile(r"^\s*(```|~~~)")
_YAML_FM = re.compile(r"\A---[ \t]*\n(.*?)\n---[ \t]*\n", re.S)
_TOML_FM = re.compile(r"\A\+\+\+[ \t]*\n(.*?)\n\+\+\+[ \t]*\n", re.S)
_INLINE_CODE = re.compile(r"`[^`\n]+`")

_PROSE_RULES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"<!--.*?-->", re.S), ""),
    (re.compile(r"\{/\*.*?\*/\}", re.S), ""),
    (re.compile(r"^import\s+.+?\s+from\s+['\"][^'\"]+['\"];?[ \t]*$", re.M), ""),
    (re.compile(r"^import\s+['\"][^'\"]+['\"];?[ \t]*$", re.M), ""),
    (re.compile(r"^export\s+(?:const|default|function)\b.*$", re.M), ""),
    # Docusaurus admonitions  :::note Title  ...  :::
    (re.compile(r"^:::[ \t]*(\w+)[ \t]*(.*)$", re.M), lambda m: f"> **{m[1].capitalize()}{': ' + m[2] if m[2] else ''}**"),
    (re.compile(r"^:::[ \t]*$", re.M), ""),
    # Hugo callouts {{< note >}} … {{< /note >}}
    (
        re.compile(r"\{\{[<%]\s*(note|warning|caution|tip|info|alert|callout|reuse)\b[^}]*[%>]\}\}", re.I),
        lambda m: f"> **{m[1].capitalize()}:** ",
    ),
    # Hugo / JSX tabs keep their label
    (re.compile(r"\{\{[<%]\s*tab\s+(?:name=)?[\"']([^\"']+)[\"'][^}]*[%>]\}\}"), r"**\1**"),
    (re.compile(r"<(?:TabItem|Tab|Step|Accordion|Card|Update)\b[^>]*?\b(?:label|title)=[\"']([^\"']+)[\"'][^>]*>"), r"**\1**"),
    (re.compile(r"<(Note|Tip|Warning|Info|Check|Danger)>"), lambda m: f"> **{m[1]}:** "),
    (re.compile(r"\{\{[<%].*?[%>]\}\}", re.S), ""),
    # permalink anchors left by HTML→markdown converters: [ ](url) [#](url) [¶](url)
    (re.compile(r"\[\s*(?:#|¶|🔗|§)?\s*\]\([^)\s]*\)"), ""),
    # remaining HTML/JSX tags (text content is kept)
    (re.compile(r"</?[A-Za-z][\w.:-]*(?:\s[^<>]*)?/?>"), ""),
    (re.compile(r"[ \t]+$", re.M), ""),
]

_NOT_A_HEADING = re.compile(r"^[\w.-]+:\s*\S*[=/$]")
_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*(?:\{#([\w-]+)\})?\s*#*\s*$")


def split_frontmatter(text: str) -> tuple[dict, str]:
    for rx, loader in ((_YAML_FM, yaml.safe_load), (_TOML_FM, _load_toml)):
        m = rx.match(text)
        if m:
            try:
                meta = loader(m.group(1)) or {}
            except Exception:
                meta = {}
            return (meta if isinstance(meta, dict) else {}), text[m.end():]
    return {}, text


def _load_toml(src: str) -> dict:
    import tomllib

    return tomllib.loads(src)


def _segments(text: str) -> list[tuple[bool, str]]:
    """Split into (is_code, text) runs, fence-aware."""
    out: list[tuple[bool, list[str]]] = []
    in_fence = False
    marker = ""
    for line in text.split("\n"):
        m = _FENCE.match(line)
        if not in_fence and m:
            in_fence, marker = True, m.group(1)
            out.append((True, [line]))
            continue
        if in_fence:
            out[-1][1].append(line)
            if m and m.group(1) == marker and line.strip().startswith(marker):
                in_fence = False
            continue
        if out and not out[-1][0]:
            out[-1][1].append(line)
        else:
            out.append((False, [line]))
    return [(code, "\n".join(lines)) for code, lines in out]


def _clean_prose(text: str) -> str:
    saved: list[str] = []

    def _stash(m: re.Match[str]) -> str:
        saved.append(m.group(0))
        return f"\x00{len(saved) - 1}\x00"

    text = _INLINE_CODE.sub(_stash, text)
    for rx, repl in _PROSE_RULES:
        text = rx.sub(repl, text)
    text = html.unescape(text)
    return re.sub(r"\x00(\d+)\x00", lambda m: saved[int(m[1])], text)


def clean(body: str) -> str:
    parts = [seg if code else _clean_prose(seg) for code, seg in _segments(body)]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(parts)).strip()


def slugify(text: str) -> str:
    text = re.sub(r"[`*_\[\]()]", "", text.lower())
    text = re.sub(r"[^\w\s-]", "", text)
    return re.sub(r"\s+", "-", text.strip())


@dataclass
class _Section:
    stack: list[str]
    anchor: str
    lines: list[str]


def chunk(body: str, title: str, max_chars: int = 2400, min_chars: int = 40, small: int = 700) -> list[Chunk]:
    """Split cleaned markdown on h1-h3 headings, merge runs of tiny sections (generated API
    references), then pack long sections by block without splitting code fences."""
    sections: list[_Section] = [_Section([title], "", [])]
    stack: list[tuple[int, str]] = []
    in_fence = False
    marker = ""
    for line in body.split("\n"):
        fm = _FENCE.match(line)
        if fm:
            if not in_fence:
                in_fence, marker = True, fm.group(1)
            elif line.strip().startswith(marker):
                in_fence = False
        hm = None if in_fence or fm else _HEADING.match(line)
        if hm and _NOT_A_HEADING.match(hm.group(2)):  # e.g. "# yaml-language-server: $schema=…"
            hm = None
        if hm and len(hm.group(1)) <= 3:
            level, text = len(hm.group(1)), _unescape(hm.group(2).strip())
            stack = [(lv, t) for lv, t in stack if lv < level] + [(level, text)]
            names = [t for _, t in stack]
            if names and names[0] == title:
                names = names[1:]
            sections.append(_Section([title, *names], hm.group(3) or slugify(text), [line]))
        else:
            sections[-1].lines.append(line)

    merged: list[tuple[list[str], str, str]] = []  # (stack, anchor, text)
    for sec in sections:
        text = "\n".join(sec.lines).strip()
        body_only = _HEADING.sub("", text, count=1).strip() if text.startswith("#") else text
        if len(body_only) < min_chars:
            continue
        if merged:
            pstack, panchor, ptext = merged[-1]
            if (len(text) < small or len(ptext) < small) and len(ptext) + len(text) + 2 <= max_chars:
                merged[-1] = (_common(pstack, sec.stack), panchor, f"{ptext}\n\n{text}")
                continue
        merged.append((sec.stack, sec.anchor, text))

    chunks: list[Chunk] = []
    for stk, anchor, text in merged:
        for piece in _pack(text, max_chars):
            chunks.append(Chunk(len(chunks), " › ".join(stk), anchor, piece))
    return chunks


def _common(a: list[str], b: list[str]) -> list[str]:
    out = []
    for x, y in zip(a, b):
        if x != y:
            break
        out.append(x)
    return out or a[:1]


def _unescape(text: str) -> str:
    return re.sub(r"\\([\\`*_{}\[\]()#+\-.!<>])", r"\1", text)


def _pack(text: str, max_chars: int) -> list[str]:
    if len(text) <= max_chars:
        return [text]
    blocks: list[str] = []
    for code, seg in _segments(text):
        if code:
            blocks.append(seg)
        else:
            blocks.extend(b for b in re.split(r"\n\s*\n", seg) if b.strip())
    out, cur = [], ""
    for b in blocks:
        # never emit a lone heading / tiny lead-in: glue it to the next block (even a big code fence)
        if cur and len(cur) >= 300 and len(cur) + len(b) + 2 > max_chars:
            out.append(cur)
            cur = b
        else:
            cur = f"{cur}\n\n{b}" if cur else b
    if cur:
        out.append(cur)
    return out


def first_h1(body: str) -> str | None:
    in_fence = False
    for line in body.split("\n"):
        if _FENCE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence and line.startswith("# "):
            return line[2:].strip()
    return None
