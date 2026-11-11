"""Hugo single-sourcing support: include shortcodes + version/section conditionals.

Many Hugo doc sites (e.g. agentgateway, Solo.io docs-theme-extras) keep page bodies in a
shared assets tree and stitch them per version/section:

    {{< reuse "agw-docs/pages/about/architecture.md" >}}
    {{< version exclude-if="1.5.x,1.6.x" >}} … {{< /version >}}
    {{< conditional-text include-if="kubernetes" >}} … {{< /conditional-text >}}

Without resolving these, pages are empty wrappers. We evaluate them like Hugo would,
against a per-docset context: {"version": "1.7.x", "section": "kubernetes", ...}.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from oss_docs_mcp.markdown import split_frontmatter
from oss_docs_mcp.models import HugoSpec

_ATTR = re.compile(r"([\w-]+)=[\"']([^\"']*)[\"']")


def resolve(body: str, checkout: Path, spec: HugoSpec, ctx: dict[str, str], depth: int = 0) -> str:
    if depth > 6:
        return body
    if spec.include_shortcodes:
        names = "|".join(map(re.escape, spec.include_shortcodes))
        rx = re.compile(r"\{\{[<%]\s*(?:" + names + r")\s+[\"']([^\"']+)[\"'][^}]*[%>]\}\}")

        def _include(m: re.Match[str]) -> str:
            for d in spec.include_dirs:
                p = checkout / d / m.group(1).lstrip("/")
                if p.is_file():
                    _, inc = split_frontmatter(p.read_text(encoding="utf-8", errors="replace"))
                    return resolve(inc, checkout, spec, ctx, depth + 1)
            return ""

        body = rx.sub(_include, body)
    for name in spec.drop_shortcodes:
        n = re.escape(name)
        body = re.sub(r"\{\{[<%]\s*" + n + r"\b[^}]*[%>]\}\}.*?\{\{[<%]\s*/\s*" + n + r"\s*[%>]\}\}", "", body, flags=re.S)
    return _conditionals(body, spec, ctx) if spec.conditionals else body


def _conditionals(text: str, spec: HugoSpec, ctx: dict[str, str]) -> str:
    names = "|".join(map(re.escape, spec.conditionals))
    # innermost first: the body may not contain another opening of a conditional shortcode
    rx = re.compile(
        r"\{\{[<%]\s*(" + names + r")\s+([^}]*?)\s*[%>]\}\}"
        r"((?:(?!\{\{[<%]\s*(?:" + names + r")\s).)*?)"
        r"\{\{[<%]\s*/\s*\1\s*[%>]\}\}",
        re.S,
    )

    def _eval(m: re.Match[str]) -> str:
        value = ctx.get(spec.conditionals[m.group(1)], "")
        attrs = dict(_ATTR.findall(m.group(2)))
        inc = [x.strip() for x in attrs.get("include-if", "").split(",") if x.strip()]
        exc = [x.strip() for x in attrs.get("exclude-if", "").split(",") if x.strip()]
        keep = (not inc or value in inc) and value not in exc
        return m.group(3) if keep else ""

    for _ in range(20):
        new = rx.sub(_eval, text)
        if new == text:
            break
        text = new
    return text


def site_versions(checkout: Path, git_show) -> dict[str, str]:
    """dir/linkVersion → version from hugo config `params.versions` (docs-theme-extras style)."""
    for name in ("hugo.yaml", "hugo.yml", "config.yaml"):
        raw = git_show(checkout, name)
        if not raw:
            continue
        try:
            cfg = yaml.safe_load(raw) or {}
        except yaml.YAMLError:
            continue
        out = {}
        for v in (cfg.get("params") or {}).get("versions") or []:
            if isinstance(v, dict) and v.get("version"):
                out[str(v.get("linkVersion") or v["version"])] = str(v["version"])
        return out
    return {}
