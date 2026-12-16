"""Opt-in feature flags for Batch C Harness experiments (all disabled by default)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

EXPERIMENT_KEYS = (
    "ui_acceptance",
    "independent_review",
    "handoff",
    "tool_discovery",
)


def load_harness_experiments(cfg: Mapping[str, Any] | None = None) -> dict[str, bool]:
    """Load experiment switches; any missing/non-dict config defaults all switches to False."""
    if cfg is None:
        try:
            import config as root_config

            cfg = root_config._load(managed=True)
        except Exception:
            cfg = {}
    raw = cfg.get("harness_experiments") if isinstance(cfg, Mapping) else None
    mapping = raw if isinstance(raw, Mapping) else {}
    return {key: bool(mapping.get(key) is True) for key in EXPERIMENT_KEYS}


def is_experiment_enabled(name: str, cfg: Mapping[str, Any] | None = None) -> bool:
    return bool(load_harness_experiments(cfg).get(str(name or ""), False))
