"""内置 MCP 服务预设。

这些服务随版本内置在 星桥（GUI）/ ``/mcp``（CLI）配置器中，所有用户更新后即可一键启用。
不随包分发任何 API Key：需要 Key 的服务在启用前提示用户自行注册获取。
"""

from __future__ import annotations

from urllib.parse import quote

BUILTIN_MCP_PRESETS = (
    {
        "id": "exa",
        "title": "Exa 搜索",
        "description": "海外网页搜索与正文抓取（web_search_exa / web_fetch_exa），适合查最新资料与开源替代。",
        "quota_note": "免 Key 可试用（限流）；注册后月送 $10（约 2500 次）",
        "url": "https://mcp.exa.ai/mcp?tools=web_search_exa,web_fetch_exa",
        "url_with_key": (
            "https://mcp.exa.ai/mcp?tools=web_search_exa,web_fetch_exa&exaApiKey={api_key}"
        ),
        "headers": {},
        "api_key_required": False,
        "api_key_label": "Exa API Key（可选）",
        "api_key_hint": "免 Key 即可直接启用；如需更高额度，可在 Exa 控制台注册后创建 API Key。",
        "signup_url": "https://dashboard.exa.ai/api-keys",
    },
    {
        "id": "tavily",
        "title": "Tavily 搜索",
        "description": "面向 AI 的实时网页搜索与正文提取（tavily_search / tavily_extract 等），国内可直连。",
        "quota_note": "不绑卡月送 1000 积分（普通搜索 1 分/次，深研/爬取更耗积分）",
        "url": "https://mcp.tavily.com/mcp/?tavilyApiKey={api_key}",
        "headers": {},
        "api_key_required": True,
        "api_key_label": "Tavily API Key",
        "api_key_hint": "到 Tavily 官网注册，在 Dashboard 复制 API Key（tvly- 开头）。",
        "signup_url": "https://app.tavily.com/home",
    },
    {
        "id": "yuanbao",
        "title": "腾讯元宝搜索",
        "description": "腾讯云元宝搜索（SearchPro），可合规检索微信公众号长文，补足国内资讯。",
        "quota_note": "官方月免 2000 次，超额按量计费",
        "url": "https://api.wsa.cloud.tencent.com/Mcp",
        "headers": {"Authorization": "Bearer {api_key}"},
        "api_key_required": True,
        "api_key_label": "元宝搜索 API KEY",
        "api_key_hint": "到腾讯云控制台开通元宝搜索，在「服务 API KEY」创建密钥（sk- 开头）。",
        "signup_url": "https://console.cloud.tencent.com/wsapi/index",
    },
    {
        "id": "tokenrhythm",
        "title": "基元律动工具（网页搜索 / 网页抓取）",
        "description": "基元律动 Web Search 与 Web Fetch（阿里云 IQS）：搜索公开网页并提取正文。",
        "quota_note": "按次计费：网页搜索 ¥40/千次、网页抓取 ¥7/千次（仅成功调用计费）",
        "url": "https://tokenrhythm.studio/v1/mcp",
        "headers": {"Authorization": "Bearer {api_key}"},
        "api_key_required": True,
        # 已登录基元律动账号时，模型配置里绑定了专属 API Key，启用时自动取用并校验
        "auto_key_source": "tokenrhythm",
        "api_key_label": "基元律动 API Key",
        "api_key_hint": (
            "已登录基元律动账号时自动使用模型配置里绑定的 API Key；"
            "也可到基元律动用户中心创建 API Key（sk_ 开头）后填入。"
        ),
        "signup_url": "https://tokenrhythm.studio/account/keys",
    },
)


def list_builtin_presets() -> list[dict]:
    """返回内置预设的公开元数据副本（不含任何密钥）。"""
    return [dict(preset) for preset in BUILTIN_MCP_PRESETS]


def get_builtin_preset(preset_id: str):
    wanted = str(preset_id or "").strip().lower()
    for preset in BUILTIN_MCP_PRESETS:
        if preset["id"] == wanted:
            return preset
    return None


def _substitute_api_key(template: str, api_key: str, *, url: bool) -> str:
    if "{api_key}" not in template:
        return template
    if not api_key:
        raise ValueError("该服务需要 API Key，请先注册并获取后再启用")
    replacement = quote(api_key, safe="") if url else api_key
    return template.replace("{api_key}", replacement)


def build_builtin_server_config(preset: dict, api_key: str | None = None) -> tuple[str, dict]:
    """把内置预设 + 用户输入的 API Key 展开成 mcp.json 的 ``(url, headers)``。"""
    key = str(api_key or "").strip()
    if any(ch.isspace() for ch in key):
        raise ValueError("API Key 不能包含空白字符")
    if preset.get("api_key_required") and not key:
        raise ValueError("该服务需要 API Key，请先注册并获取后再启用")
    url = str(preset.get("url") or "")
    if key and "{api_key}" not in url and preset.get("url_with_key"):
        url = str(preset.get("url_with_key") or "")
    url = _substitute_api_key(url, key, url=True)
    headers = {}
    for name, template in (preset.get("headers") or {}).items():
        headers[str(name)] = _substitute_api_key(str(template), key, url=False)
    return url, headers


def resolve_builtin_api_key(preset: dict, api_key: str | None = None) -> tuple[str, str]:
    """解析并校验预设的 API Key，返回 ``(可用 Key, 状态)``。

    状态取值：
    - ``ok``：拿到了可用 Key（手动传入，或从基元律动登录态自动解析）；
    - ``missing``：未提供 Key，也无法自动解析；
    - ``invalid``：Key 明确不可用（如 401/403）；
    - ``error``：校验请求失败（网络异常等），无法确认 Key 可用。
    """
    key = str(api_key or "").strip()
    if any(ch.isspace() for ch in key):
        raise ValueError("API Key 不能包含空白字符")
    source = str(preset.get("auto_key_source") or "").strip().lower()
    if not key and source == "tokenrhythm":
        try:
            from core import tokenrhythm_auth

            key = str(tokenrhythm_auth.current_api_key() or "").strip()
        except Exception:
            key = ""
        if not key:
            return "", "missing"
    if not key:
        return "", "missing"
    if source == "tokenrhythm":
        try:
            from core import tokenrhythm_auth

            status = tokenrhythm_auth.api_key_status(key)
        except Exception:
            status = "error"
        if status == "ok":
            return key, "ok"
        return "", status if status in ("invalid", "error") else "error"
    return key, "ok"
