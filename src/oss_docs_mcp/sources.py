from __future__ import annotations

from pathlib import Path

import yaml

from oss_docs_mcp import config
from oss_docs_mcp.models import SourceSpec


def load_source(path: Path) -> SourceSpec:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    spec = SourceSpec.model_validate(data)
    if spec.id != path.stem:
        raise ValueError(f"{path.name}: id '{spec.id}' must match the file name")
    return spec


def load_sources(directory: Path | None = None) -> dict[str, SourceSpec]:
    directory = directory or config.sources_dir()
    return {s.id: s for s in (load_source(p) for p in sorted(directory.glob("*.yaml")))}
