from dataclasses import dataclass
from enum import Enum


class PermissionRisk(str, Enum):
    QUERY = "query"
    NORMAL_MUTATION = "normal_mutation"
    SENSITIVE_MUTATION = "sensitive_mutation"
    CATASTROPHIC = "catastrophic"


class PermissionAction(str, Enum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


@dataclass(frozen=True)
class PermissionFacts:
    mode: str
    risk: PermissionRisk
    plan_internal: bool = False
    outside_workspace: bool = False
    sandbox_restricted: bool = True
    task_sandbox_bypass: bool = False
    task_grant_hit: bool = False
    project_rule_hit: bool = False
    ai_output_write: bool = False


@dataclass(frozen=True)
class PermissionDecision:
    action: PermissionAction
    reason: str


def is_sandbox_restricted(mode: str, *, credential_write: bool = False) -> bool:
    """沙盒限制的单一事实源：
    - 凭据写入始终受限；
    - 「完全访问 (full)」放行工作区外普通读写；
    - 「只读规划 (plan)」沙盒默认放开用于只读分析，但所有写入/修改/删除由 decide_permission 直接硬拒绝。
    """
    if credential_write:
        return True
    return str(mode or "").strip().lower() not in {"full", "plan"}


def decide_permission(facts: PermissionFacts) -> PermissionDecision:
    if facts.risk is PermissionRisk.CATASTROPHIC:
        return PermissionDecision(PermissionAction.DENY, "catastrophic_denied")

    if (
        facts.mode == "plan"
        and not facts.plan_internal
        and (facts.risk is not PermissionRisk.QUERY or facts.ai_output_write)
    ):
        return PermissionDecision(PermissionAction.DENY, "plan_mutation_denied")

    if facts.plan_internal:
        return PermissionDecision(PermissionAction.ALLOW, "plan_internal_allow")

    # 只读操作（只读工具或只读命令）在所有权限模式下直接放行，不进入沙盒边界/模式询问分支
    if facts.risk is PermissionRisk.QUERY:
        return PermissionDecision(PermissionAction.ALLOW, "query_allow")

    if (
        facts.outside_workspace
        and facts.sandbox_restricted
        and not facts.task_sandbox_bypass
    ):
        return PermissionDecision(
            PermissionAction.ASK,
            "sandbox_boundary_requires_confirmation",
        )

    if facts.project_rule_hit:
        return PermissionDecision(PermissionAction.ALLOW, "project_rule_hit")

    if facts.task_grant_hit:
        return PermissionDecision(PermissionAction.ALLOW, "task_grant_hit")

    if facts.ai_output_write:
        return PermissionDecision(PermissionAction.ALLOW, "ai_output_dir_allow")

    if facts.mode == "confirm":
        return PermissionDecision(
            PermissionAction.ASK,
            "confirm_requires_confirmation",
        )

    if facts.mode == "accept_edits":
        if facts.risk is PermissionRisk.SENSITIVE_MUTATION:
            return PermissionDecision(
                PermissionAction.ASK,
                "sensitive_requires_confirmation",
            )
        return PermissionDecision(PermissionAction.ALLOW, "normal_mutation_allow")

    if facts.mode == "auto_decision":
        return PermissionDecision(
            PermissionAction.ASK,
            "auto_decision_requires_jev",
        )

    if facts.mode == "full":
        return PermissionDecision(PermissionAction.ALLOW, "full_mode_allow")

    return PermissionDecision(
        PermissionAction.ASK,
        "unknown_mode_requires_confirmation",
    )
