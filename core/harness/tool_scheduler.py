from __future__ import annotations

import json
import os
from pathlib import Path

from core.harness.tool_pipeline import ToolBatch
from core.tool_registry import ToolRegistry

_CROSS_FILE_WRITE_TOOLS = frozenset({"edit_file", "write_file", "multi_edit"})


def _parse_call_arguments(tool_call: dict) -> dict | None:
    raw = (tool_call.get("function") or {}).get("arguments", "{}")
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str):
        return None
    try:
        parsed = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _is_readonly_command_call(tool_call: dict) -> bool:
    args = _parse_call_arguments(tool_call)
    if not args:
        return False
    if args.get("run_in_background"):
        return False
    if str(args.get("shell_id") or "").strip():
        return False
    command = str(args.get("command") or "").strip()
    if not command:
        return False
    try:
        from core.command_policy import classify_command_risk
        from core.permission_policy import PermissionRisk

        return classify_command_risk(command) is PermissionRisk.QUERY
    except Exception:
        return False


def _canonical_in_workspace_write_path(tool_call: dict, workdir: str) -> str | None:
    args = _parse_call_arguments(tool_call)
    if not args:
        return None
    file_path = str(args.get("file_path") or "").strip()
    if not file_path or not workdir:
        return None
    try:
        ws_root = Path(workdir).resolve(strict=False)
        candidate = Path(file_path)
        if not candidate.is_absolute():
            candidate = ws_root / candidate
        # 符号链接目标保守走串行，避免别名指向同一底层文件。
        if candidate.is_symlink():
            return None
        resolved = candidate.resolve(strict=False)
        try:
            resolved.relative_to(ws_root)
        except ValueError:
            return None
        return os.path.normcase(str(resolved))
    except OSError:
        return None


def plan_tool_batches(
    tool_calls: list[dict],
    registry: ToolRegistry,
    *,
    max_concurrency: int = 4,
    allow_dynamic_parallel: bool = False,
    allow_cross_file_writes: bool = False,
    workdir: str | None = None,
) -> tuple[ToolBatch, ...]:
    if isinstance(max_concurrency, bool) or not isinstance(max_concurrency, int):
        raise ValueError("max_concurrency 必须是整数")
    if max_concurrency < 1:
        raise ValueError("max_concurrency 必须为正整数")

    calls = list(tool_calls)
    count = len(calls)

    # lane: "read"（只读/只读命令并发批）、"write"（跨文件写并发批）、"serial"（独占批）
    lanes: list[str] = []
    write_keys: list[str | None] = []
    dependencies: list[tuple[int, ...] | None] = []
    effective_workdir = workdir or ""
    if allow_dynamic_parallel and allow_cross_file_writes and not effective_workdir:
        try:
            from core.workspace_context import get_workdir

            effective_workdir = str(get_workdir() or "")
        except Exception:
            effective_workdir = ""

    for tool_call in calls:
        name = tool_call["function"]["name"]
        try:
            spec = registry.get(name)
        except KeyError:
            lanes.append("serial")
            write_keys.append(None)
            dependencies.append(None)
            continue

        static_parallel = bool(getattr(spec, "parallel_safe", False))
        lane = "read" if static_parallel else "serial"
        wkey: str | None = None
        if not static_parallel and allow_dynamic_parallel:
            if name == "execute_command" and _is_readonly_command_call(tool_call):
                lane = "read"
            elif allow_cross_file_writes and name in _CROSS_FILE_WRITE_TOOLS:
                wkey = _canonical_in_workspace_write_path(tool_call, effective_workdir)
                if wkey is not None:
                    lane = "write"

        lanes.append(lane)
        write_keys.append(wkey)
        declared = getattr(spec, "depends_on", None)
        if declared is None:
            dependencies.append(None)
            continue
        try:
            normalized = tuple(declared)
        except TypeError as error:
            raise ValueError(
                f"工具 {name} 的 depends_on 必须是调用序号元组"
            ) from error
        dependencies.append(normalized or None)

    _assert_acyclic(dependencies, count)
    layers = _resolve_layers(dependencies, count)

    per_layer: dict[int, list[int]] = {}
    for index, layer in enumerate(layers):
        per_layer.setdefault(layer, []).append(index)

    planned: list[tuple[bool, list[int]]] = []
    pending_parallel: list[int] = []
    pending_lane: str | None = None
    pending_write_paths: set[str] = set()

    def flush_parallel() -> None:
        nonlocal pending_lane
        if pending_parallel:
            planned.append((True, list(pending_parallel)))
            pending_parallel.clear()
        pending_lane = None
        pending_write_paths.clear()

    for layer in sorted(per_layer):
        for index in per_layer[layer]:
            lane = lanes[index]
            if lane == "read":
                if pending_lane is not None and pending_lane != "read":
                    flush_parallel()
                pending_lane = "read"
                pending_parallel.append(index)
                if len(pending_parallel) >= max_concurrency:
                    flush_parallel()
            elif lane == "write":
                wkey = write_keys[index]
                if (
                    pending_lane is not None
                    and (pending_lane != "write" or wkey in pending_write_paths)
                ):
                    flush_parallel()
                pending_lane = "write"
                pending_parallel.append(index)
                if wkey is not None:
                    pending_write_paths.add(wkey)
                if len(pending_parallel) >= max_concurrency:
                    flush_parallel()
            else:
                # 非并行安全工具必须独占一批：先 flush 已累积的并行批，
                # 保证它既不与其它调用并发，也不越过后续调用。
                flush_parallel()
                planned.append((False, [index]))
        # 跨层不合并：层 N 的所有批次都必须先于层 N+1。
        flush_parallel()

    _assert_batches_respect_dependencies(planned, dependencies)
    return tuple(
        ToolBatch(parallel, tuple(calls[index] for index in indices))
        for parallel, indices in planned
    )


def _resolve_layers(
    dependencies: list[tuple[int, ...] | None],
    count: int,
) -> list[int]:
    layers = [0] * count
    for index, deps in enumerate(dependencies):
        if not deps:
            continue
        resolved: list[int] = []
        for dep in deps:
            if isinstance(dep, bool) or not isinstance(dep, int):
                raise ValueError(
                    f"第 {index} 个工具调用的依赖序号必须是整数，实际为 {dep!r}"
                )
            if dep < 0 or dep >= count:
                raise ValueError(
                    f"第 {index} 个工具调用的依赖序号 {dep} 越界"
                    f"（本次共 {count} 个工具调用，合法序号 0..{count - 1}）"
                )
            if dep >= index:
                raise ValueError(
                    f"第 {index} 个工具调用不能依赖序号 {dep}："
                    "只支持后向依赖（被依赖的调用必须先于自身出现）"
                )
            resolved.append(dep)
        layers[index] = max(layers[dep] for dep in resolved) + 1
    return layers


def _assert_acyclic(
    dependencies: list[tuple[int, ...] | None],
    count: int,
) -> None:
    if not any(dependencies):
        return
    indegree = [0] * count
    dependents: list[list[int]] = [[] for _ in range(count)]
    for index, deps in enumerate(dependencies):
        unique = {
            dep
            for dep in (deps or ())
            if isinstance(dep, int) and not isinstance(dep, bool) and 0 <= dep < count
        }
        indegree[index] = len(unique)
        for dep in unique:
            dependents[dep].append(index)
    ready = [index for index in range(count) if indegree[index] == 0]
    settled = 0
    while ready:
        node = ready.pop()
        settled += 1
        for dependent in dependents[node]:
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                ready.append(dependent)
    if settled != count:
        raise ValueError(
            "工具调用依赖存在环：依赖图必须是 DAG（不允许相互依赖或自我依赖）"
        )


def _assert_batches_respect_dependencies(
    planned: list[tuple[bool, list[int]]],
    dependencies: list[tuple[int, ...] | None],
) -> None:
    if not any(dependencies):
        return
    batch_of: dict[int, int] = {}
    for batch_index, (_parallel, indices) in enumerate(planned):
        for index in indices:
            batch_of[index] = batch_index
    for index, deps in enumerate(dependencies):
        for dep in deps or ():
            if batch_of.get(dep) == batch_of[index]:
                raise ValueError(
                    f"第 {index} 个工具调用与其依赖 {dep} 落在同一批："
                    "依赖必须先于依赖方完成（调度器内部不变量被破坏）"
                )