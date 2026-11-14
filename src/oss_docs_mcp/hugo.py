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
        # quoted path ({{< reuse "a/b.md" >}}) or bare name ({{< boilerplate gateway-api-support >}} → <name>.md)
        rx = re.compile(r"\{\{[<%]\s*(?:" + names + r")\s+(?:[\"']([^\"']+)[\"']|([^\s\"'%>}]+))[^}]*[%>]\}\}")

        def _include(m: re.Match[str]) -> str:
            name = (m.group(1) or m.group(2)).lstrip("/")
            for d in spec.include_dirs:
                for p in (checkout / d / name, checkout / d / f"{name}.md"):
                    if p.is_file():
                        _, inc = split_frontmatter(p.read_text(encoding="utf-8", errors="replace"))
                        return resolve(inc, checkout, spec, ctx, depth + 1)
            return ""

        body = rx.sub(_include, body)
    for name in spec.drop_shortcodes:
        n = re.escape(name)
        body = re.sub(r"\{\{[<%]\s*" + n + r"\b[^}]*[%>]\}\}.*?\{\{[<%]\s*/\s*" + n + r"\s*[%>]\}\}", "", body, flags=re.S)
    if spec.variables:
        values = _Blank(ctx)
        for name, tmpl in spec.variables.items():
            body = re.sub(r"\{\{[<%]\s*" + re.escape(name) + r"\s*[%>]\}\}", lambda _m, t=tmpl: t.format_map(values), body)
    if spec.code_shortcodes:
        body = _code_fences(body, spec.code_shortcodes)
    return _conditionals(body, spec, ctx) if spec.conditionals else body


class _Blank(dict):
    def __missing__(self, key: str) -> str:
        return ""


_SAMPLE_LINK = re.compile(r"@([\w.-]+(?:/[\w.-]+)+)@")  # Istio: `kubectl apply -f @samples/x.yaml@` renders a link


def _code_fences(body: str, names: list[str]) -> str:
    """{{< text bash >}} … {{< /text >}} → fenced code block (same indentation), so it is kept verbatim."""
    n = "|".join(map(re.escape, names))
    body = re.sub(r"<!--\s*\{\{<[^\n]*?>\}\}\s*-->[ \t]*\n?", "", body)  # hidden test-only snippets
    rx = re.compile(r"^([ \t]*)\{\{<\s*(?:" + n + r")\b\s*([^}\n]*?)\s*>\}\}[ \t]*\n(.*?)\n?[ \t]*\{\{<\s*/\s*(?:" + n + r")\s*>\}\}",
                    re.S | re.M)

    def _fence(m: re.Match[str]) -> str:
        indent, args, code = m.group(1), m.group(2), m.group(3)
        named = re.search(r"syntax=[\"']?(\w+)", args)  # {{< text syntax=bash snip_id=x >}} or {{< text bash >}}
        lang = named.group(1) if named else next((w for w in args.split() if "=" not in w), "")
        if not re.search(r"expandlinks=[\"']?false", args):
            code = _SAMPLE_LINK.sub(r"\1", code)
        mark = "~~~" if "```" in code else "```"
        return f"{indent}{mark}{'' if lang == 'plain' else lang}\n{code}\n{indent}{mark}"

    return rx.sub(_fence, body)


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


def site_vars(checkout: Path, git_show, vars_file: str) -> dict[str, str]:
    """Scalar site variables of `vars_file` (read from git, not checked out) + `<key>_dashed` (1.32.0 → 1-32-0)."""
    try:
        data = yaml.safe_load(git_show(checkout, vars_file) or "") or {}
    except yaml.YAMLError:
        return {}
    out = {str(k): str(v) for k, v in data.items() if isinstance(v, (str, int, float)) and not isinstance(v, bool)}
    out.update({f"{k}_dashed": v.replace(".", "-") for k, v in list(out.items())})
    return out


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
