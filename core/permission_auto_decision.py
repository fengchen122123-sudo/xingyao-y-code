from __future__ import annotations

import logging

from core.permission_policy import (
    PermissionAction,
    PermissionDecision,
)

logger = logging.getLogger(__name__)

_STATE_LIMIT = 500
_DETAIL_LIMIT = 240

_AUTO_PERMISSION_OPTIONS = ("allow", "ask_user", "deny")
_AUTO_PERMISSION_QUESTION = {
    "type": "choice",
    "instructions": (
        "当前会话处于「自动决策」模式，请根据工具名、风险等级、目标与参数评估是否应当执行本次操作："
        "allow=常规开发/任务推进所需的合理操作且风险可控，直接放行；"
        "若状态标注「工作区外：沙盒已解除，允许访问」，说明用户已放开目录外访问，"
        "该路径本身不构成风险，不要据此转交用户确认；"
        "ask_user=涉及破坏性删除、Git 远端强制推送、外部不可逆副作用或意图明显存疑，转交用户亲自确认；"
        "deny=明显危险、越权、敏感信息泄露风险或与常规开发相悖的操作，直接拒绝。"
    ),
    "criteria": {
        "allow": "风险可控且符合任务推进需要，自动放行本次操作",
        "ask_user": "风险较高、影响外部/远端或意图不够明确，转交用户弹窗确认",
        "deny": "明显危险、破坏性或存在越权/泄露风险，直接拒绝执行",
    },
}

_AUTO_SANDBOX_OPTIONS = ("allow_once", "allow_task_sandbox", "ask_user", "deny")
_AUTO_SANDBOX_QUESTION = {
    "type": "choice",
    "instructions": (
        "当前会话处于「自动决策」模式，Agent 申请访问当前工作区之外的路径（已排除系统安装目录与凭据文件写入）。"
        "请根据工具名、风险等级、目标路径与参数决定处理方式："
        "allow_once=本次访问该外部路径合理可控，仅放行这一次（下次访问工作区外仍需评估）；"
        "allow_task_sandbox=任务明确需要持续跨目录协作且目标安全可控，本次放行并在当前任务内持续放行工作区外普通访问；"
        "ask_user=路径敏感、写入破坏性较高或意图明显存疑，转交用户本人弹窗确认；"
        "deny=明显越权、涉及隐私/系统敏感位置或存在泄露风险，直接拒绝执行。"
    ),
    "criteria": {
        "allow_once": "仅本次放行该工作区外访问",
        "allow_task_sandbox": "本次放行，并在当前任务内持续放行工作区外普通访问",
        "ask_user": "风险较高或意图不够明确，转交用户本人弹窗确认",
        "deny": "明显危险、越权或涉及敏感路径，直接拒绝执行",
    },
}

_AUTO_QUESTION_INSTRUCTIONS = (
    "当前会话处于「自动决策」模式，Agent 向用户提出澄清或路径选择问题。"
    "请优先替用户从候选项（option_1..option_N）中选择最合理、稳妥且符合当前工程语境的一项继续推进；"
    "仅当问题明显涉及个人主观审美偏好、账号凭据/隐私输入或高风险不可逆拍板时，才选择 ask_user 转交用户本人确认。"
)
_ASK_USER_CRITERIA = "转交用户亲自确认（仅当问题涉及主观偏好、账号凭据/隐私或高风险不可逆拍板时使用）"


def _collapse(text, limit: int) -> str:
    """折叠空白、脱敏并截断，避免敏感文本进入 JEV 请求与审计。"""
    if text is None:
        return ""
    from core.decision_gateway import redact_sensitive

    cleaned = redact_sensitive(" ".join(str(text).split())).strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit]


def _format_tool_detail(function_name: str, arguments: dict | None) -> str:
    """提取单次权限请求的核心参数摘要（脱敏并限长）。"""
    args = dict(arguments or {})
    if function_name == "execute_command":
        cmd = _collapse(args.get("command") or "", _DETAIL_LIMIT)
        shell_id = _collapse(args.get("shell_id") or "", 40)
        parts = [f"命令：{cmd or '（空）'}"]
        if shell_id:
            parts.append(f"解释器：{shell_id}")
        if args.get("run_in_background"):
            parts.append("后台运行：是")
        return "\n".join(parts)

    if function_name in {"write_file", "edit_file", "multi_edit"}:
        file_path = _collapse(args.get("file_path") or args.get("path") or "", 180)
        lines = [f"文件：{file_path or '（未指定）'}"]
        if function_name == "multi_edit":
            edits = args.get("edits")
            count = len(edits) if isinstance(edits, list) else 0
            lines.append(f"批量修改处数：{count}")
        elif function_name == "write_file":
            content = str(args.get("content") or "")
            lines.append(f"写入字符数：{len(content)}")
        else:
            preview = _collapse(args.get("replacement_content") or "", 100)
            if preview:
                lines.append(f"替换预览：{preview}")
        return "\n".join(lines)

    if not args:
        return "参数：无"
    pairs = []
    for key, val in list(args.items())[:5]:
        k = _collapse(key, 32)
        v = _collapse(val, 80)
        if k:
            pairs.append(f"{k}={v}")
    return f"参数：{_collapse('; '.join(pairs), _DETAIL_LIMIT)}" if pairs else "参数：无"


def _build_permission_state(
    function_name: str,
    arguments: dict | None,
    risk,
    source: str,
    outside_workspace: bool,
    sandbox_restricted: bool = True,
) -> str:
    risk_value = getattr(risk, "value", risk) or "unknown"
    detail = _format_tool_detail(function_name, arguments)
    # 标记必须与权限层的 sandbox_restricted 同口径：沙盒已解除时路径越界不再是
    # 风险因素，继续输出裸「是」会把用户已授权的路径当成疑点喂给决策模型，
    # 造成「沙盒已解除却反复要求确认」。
    if not outside_workspace:
        outside_label = "否"
    elif sandbox_restricted:
        outside_label = "是"
    else:
        outside_label = "沙盒已解除，允许访问"
    state = (
        f"工具：{_collapse(function_name, 60) or 'unknown'}\n"
        f"风险：{risk_value}；发起方：{_collapse(source, 40) or '主代理'}；"
        f"工作区外：{outside_label}\n"
        f"{detail}"
    )
    return state[:_STATE_LIMIT]


def apply_auto_decision_to_permission(
    facts,
    decision,
    *,
    function_name: str = "",
    arguments: dict | None = None,
    source: str = "主代理",
    credential_write: bool = False,
):
    """在 ``auto_decision`` 模式下把待确认的权限与沙盒外普通路径请求交给 JEV 裁决。

    - 灾难性拒绝、凭据文件写入（``credential_write=True``）、白名单命中、只读放行一律原样返回 ``decision``；
    - ``sandbox_boundary_requires_confirmation``（非凭据写入）：交 JEV 在
      ``allow_once`` / ``allow_task_sandbox`` / ``ask_user`` / ``deny`` 中裁决；
    - ``auto_decision_requires_jev``：交 JEV 在 ``allow`` / ``ask_user`` / ``deny`` 中裁决。
    """
    try:
        if str(getattr(facts, "mode", "") or "") != "auto_decision":
            return decision
        if decision is None or decision.action is not PermissionAction.ASK:
            return decision

        is_sandbox_boundary = (
            decision.reason == "sandbox_boundary_requires_confirmation"
            and not credential_write
        )
        is_regular_jev = decision.reason == "auto_decision_requires_jev"
        if not (is_sandbox_boundary or is_regular_jev):
            return decision

        from core.decision_gateway import decide

        risk = getattr(facts, "risk", None)
        outside = bool(getattr(facts, "outside_workspace", False))
        sandbox_restricted = (
            bool(getattr(facts, "sandbox_restricted", True))
            and not bool(getattr(facts, "task_sandbox_bypass", False))
        )
        state = _build_permission_state(
            function_name,
            arguments,
            risk,
            source,
            outside,
            sandbox_restricted=sandbox_restricted,
        )
        if is_sandbox_boundary:
            picked = decide(
                "auto_permission",
                state,
                dict(_AUTO_SANDBOX_QUESTION),
                options=_AUTO_SANDBOX_OPTIONS,
                audit_extra={
                    "tool": str(function_name or "")[:64],
                    "risk": str(getattr(risk, "value", risk) or ""),
                    "outside_workspace": outside,
                    "sandbox_boundary": True,
                },
            )
            if picked == "allow_once":
                return PermissionDecision(PermissionAction.ALLOW, "jev_auto_allow_sandbox_once")
            if picked == "allow_task_sandbox":
                return PermissionDecision(PermissionAction.ALLOW, "jev_auto_allow_sandbox_task")
            if picked == "deny":
                return PermissionDecision(PermissionAction.DENY, "jev_auto_deny")
            if picked == "ask_user":
                return PermissionDecision(PermissionAction.ASK, "jev_auto_ask_sandbox")
            return decision

        picked = decide(
            "auto_permission",
            state,
            dict(_AUTO_PERMISSION_QUESTION),
            options=_AUTO_PERMISSION_OPTIONS,
            audit_extra={
                "tool": str(function_name or "")[:64],
                "risk": str(getattr(risk, "value", risk) or ""),
                "outside_workspace": outside,
            },
        )
        if picked == "allow":
            return PermissionDecision(PermissionAction.ALLOW, "jev_auto_allow")
        if picked == "deny":
            return PermissionDecision(PermissionAction.DENY, "jev_auto_deny")
        if picked == "ask_user":
            return PermissionDecision(PermissionAction.ASK, "jev_auto_ask_user")
        return decision
    except Exception as error:
        logger.debug("auto_permission 决策失败，回退人工确认: %s", error)
        return decision


def decide_ask_user_with_jev(
    question: str,
    choices: list[str] | tuple[str, ...],
    *,
    source: str = "主代理",
) -> int | None:
    try:
        items = [str(item or "").strip() for item in (choices or ())]
        if not items or len(items) > 3:
            return None

        from core.decision_gateway import decide

        criteria: dict[str, str] = {}
        option_lines: list[str] = []
        for idx, text in enumerate(items):
            key = f"option_{idx + 1}"
            collapsed = _collapse(text, 100) or f"选项{idx + 1}"
            criteria[key] = f"选择：{collapsed}"
            option_lines.append(f"{idx + 1}. {collapsed}")
        criteria["ask_user"] = _ASK_USER_CRITERIA

        state = (
            f"发起方：{_collapse(source, 40) or '主代理'}\n"
            f"问题：{_collapse(question, 220)}\n"
            "候选项：\n"
            + "\n".join(option_lines)
        )[:_STATE_LIMIT]

        picked = decide(
            "auto_question",
            state,
            {
                "type": "choice",
                "instructions": _AUTO_QUESTION_INSTRUCTIONS,
                "criteria": criteria,
            },
            options=tuple(criteria.keys()),
            audit_extra={"option_count": len(items)},
        )
        if not isinstance(picked, str) or picked == "ask_user":
            return None
        if picked.startswith("option_"):
            try:
                index = int(picked.split("_", 1)[1]) - 1
            except (TypeError, ValueError):
                return None
            if 0 <= index < len(items):
                return index
        return None
    except Exception as error:
        logger.debug("auto_question 决策失败，回退人工提问: %s", error)
        return None


def is_decision_model_enabled() -> bool:
    """决策模型（JEV）总开关是否已开启。未开启时不展示「自动决策」选项且禁止切入。"""
    try:
        from core import decision_service

        cfg = decision_service.load_decision_config()
        return bool(isinstance(cfg, dict) and cfg.get("enabled"))
    except Exception:
        return False


def get_auto_decision_readiness_warning() -> str:
    """切换到自动决策模式时检查 JEV 是否就绪；未就绪则返回友好提示，就绪返回空串。"""
    try:
        from core import decision_service

        cfg = decision_service.load_decision_config()
        if not isinstance(cfg, dict) or not bool(cfg.get("enabled")):
            return (
                "已切换到「自动决策」模式，但决策模型（JEV）尚未启用。"
                "请前往「设置 → 记忆与决策 → 决策模型（JEV）」开启；"
                "未启用前遇到权限和提问仍将回退给你确认。"
            )
        provider = decision_service._resolve_provider(cfg)
        base_url = decision_service._resolve_base_url(cfg, provider)
        keys = decision_service._load_keys(cfg, provider)
        if not base_url or not keys:
            return (
                "已切换到「自动决策」模式，但决策模型（JEV）尚未配置可用的调用通道或 API Key。"
                "请前往「设置 → 记忆与决策 → 决策模型（JEV）」检查配置并用探针验证；"
                "未就绪前遇到权限和提问仍将回退给你确认。"
            )
        return ""
    except Exception:
        return ""
