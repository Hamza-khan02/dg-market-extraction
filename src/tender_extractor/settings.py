"""Paths and run settings.

The project root is the folder that holds ``config/schema.json``. It is found from the
``TX_HOME`` environment variable, then by walking up from the current directory, then
from the location of this package (editable install).
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

# The only fields the engine may read from a scraper record. Everything else in the
# client samples is "gold" output and must never reach the extractors.
INPUT_FIELDS = ("notice_text", "notice_url", "attachments", "script_name", "crawled_at")


def _find_root() -> Path:
    env = os.environ.get("TX_HOME")
    if env:
        return Path(env).resolve()
    here = Path.cwd().resolve()
    for folder in (here, *here.parents):
        if (folder / "config" / "schema.json").is_file():
            return folder
    return Path(__file__).resolve().parents[2]


@dataclass
class Settings:
    root: Path = field(default_factory=_find_root)
    use_attachments: bool = True       # download IREPS PDFs / Mahatenders ZIPs
    offline: bool = False              # never touch the network; use the cache only
    llm: str = "none"                  # "none" = rules-only; "mock" for tests
    download_timeout: float = 45.0
    download_max_bytes: int = 60 * 1024 * 1024
    download_retries: int = 3
    request_pause: float = 0.4         # polite gap between requests to one host

    @property
    def schema_path(self) -> Path:
        return self.root / "config" / "schema.json"

    @property
    def profiles_dir(self) -> Path:
        return self.root / "config" / "profiles"

    @property
    def gold_dir(self) -> Path:
        return self.root / "data" / "gold"

    @property
    def download_dir(self) -> Path:
        return self.root / "data" / "downloads"

    @property
    def out_dir(self) -> Path:
        return self.root / "out"

    @property
    def reports_dir(self) -> Path:
        return self.root / "reports"


def source_family(script_name: str) -> str:
    """``in_mahatenders_spn`` -> ``in_mahatenders``."""
    for suffix in ("_spn", "_ca", "_amd", "_pp"):
        if script_name.endswith(suffix):
            return script_name[: -len(suffix)]
    return script_name


def doc_kind(script_name: str) -> str:
    """``spn`` (tender notice), ``ca`` (contract award) or ``amd`` (amendment)."""
    for suffix in ("spn", "ca", "amd", "pp"):
        if script_name.endswith("_" + suffix):
            return suffix
    return "spn"


@lru_cache(maxsize=None)
def _load_profile(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def load_profile(script_name: str, settings: Settings | None = None) -> dict:
    """Profile for a source family; ``generic`` when the source is unknown."""
    settings = settings or Settings()
    path = settings.profiles_dir / f"{source_family(script_name)}.yaml"
    if not path.is_file():
        path = settings.profiles_dir / "generic.yaml"
    profile = dict(_load_profile(str(path)))
    profile.setdefault("family", path.stem)
    return profile
