"""T12 工具上下文体积与领域覆盖离线对比基准脚本。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from core.harness.experiments import is_experiment_enabled  # noqa: E402
from core.harness.tool_discovery import CODING_SAMPLE_26, discover  # noqa: E402
from core.tool_registry import build_default_registry  # noqa: E402

_BENCHMARK_TASKS: tuple[dict[str, Any], ...] = (
    {
        "id": "T-CODING",
        "domain": "coding",
        "required": ("read_file", "search_code", "edit_file", "execute_command"),
        "requested": {"read_file", "search_code", "edit_file", "execute_command", "glob_files"},
    },
    {
        "id": "T-ARCHIVE",
        "domain": "archive",
        "required": ("list_sessions",),
        "requested": {"list_sessions", "read_file", "manage_task"},
    },
    {
        "id": "T-OFFICE",
        "domain": "office",
        "required": ("office_read", "office_write"),
        "requested": {"office_read", "office_write", "read_file"},
    },
    {
        "id": "T-NOVEL",
        "domain": "novel",
        "required": ("novel_status", "novel_audit"),
        "requested": {"novel_status", "novel_audit", "novel_outline", "read_file"},
    },
    {
        "id": "T-COMPUTER",
        "domain": "computer",
        "required": ("browser_pane",),
        "requested": {"browser_pane", "fetch_url", "read_file"},
    },
    {
        "id": "T-MCP",
        "domain": "mcp",
        "required": ("srv__query",),
        "requested": {"srv__query", "read_file"},
        "extra_mcp": ({"type": "function", "function": {"name": "srv__query", "parameters": {"type": "object"}}},),
    },
    {
        "id": "T-MIXED",
        "domain": "mixed",
        "required": ("read_file", "office_read", "list_sessions", "execute_command"),
        "requested": {"read_file", "office_read", "list_sessions", "execute_command", "edit_file"},
    },
)


def _json_chars(schemas: list[dict]) -> int:
    return len(json.dumps(schemas, ensure_ascii=False))


def run_tool_benchmark() -> dict[str, Any]:
    registry = build_default_registry()
    base_schemas = list(registry.api_schemas())
    base_chars = _json_chars(base_schemas)
    coding26_set = set(CODING_SAMPLE_26)
    coding26_schemas = [
        s for s in base_schemas if str(s.get("function", {}).get("name", "") or "") in coding26_set
    ]
    coding26_chars = _json_chars(coding26_schemas)

    task_rows: list[dict[str, Any]] = []
    for task in _BENCHMARK_TASKS:
        pool = list(base_schemas) + list(task.get("extra_mcp") or ())
        pool_names = tuple(str(s.get("function", {}).get("name", "") or "") for s in pool)
        discovered_names = set(discover(pool_names, task["requested"]))
        discovered_schemas = [
            s for s in pool if str(s.get("function", {}).get("name", "") or "") in discovered_names
        ]
        required = set(task["required"])
        hits = len(required & discovered_names)
        coding26_hits = len(required & coding26_set)
        task_rows.append(
            {
                "task_id": task["id"],
                "domain": task["domain"],
                "full_count": len(pool),
                "full_chars": _json_chars(pool),
                "coding26_hits": coding26_hits,
                "required_count": len(required),
                "discovery_count": len(discovered_schemas),
                "discovery_chars": _json_chars(discovered_schemas),
                "selection_accuracy": round(hits / max(len(required), 1), 4),
                "first_effective_call_ms": None,
                "tool_reload_count": 0,
            }
        )

    return {
        "online_experiment_enabled": is_experiment_enabled("tool_discovery"),
        "native_adapter_supported": False,
        "full_registry_tool_count": len(base_schemas),
        "full_registry_json_chars": base_chars,
        "coding_sample_26_count": len(coding26_schemas),
        "coding_sample_26_json_chars": coding26_chars,
        "char_diff_is_not_token_or_cost_savings": True,
        "real_input_tokens": None,
        "cache_hit_rate": None,
        "total_cost": None,
        "tasks": task_rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Y-CODE T12 offline tool discovery benchmark")
    parser.add_argument("--json", action="store_true", help="Print JSON output")
    parser.parse_args(argv)
    report = run_tool_benchmark()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
