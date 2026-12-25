"""供应商预设表。

这里只放纯数据，不含任何模型调用逻辑。
新增供应商只需在 PRESETS 里加一条，无需改动其他文件。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ProviderPreset:
    """单个供应商的静态描述。"""

    name: str
    base_url: str
    default_model: str
    key_env: str
    supports_tools: bool = True
    chat_path: str = "/chat/completions"


PRESETS: dict[str, ProviderPreset] = {
    "deepseek": ProviderPreset(
        name="deepseek",
        base_url="https://api.deepseek.com/v1",
        default_model="deepseek-flash",
        key_env="DEEPSEEK_API_KEY",
    ),
    "dashscope": ProviderPreset(
        name="dashscope",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        default_model="qwen-plus",
        key_env="DASHSCOPE_API_KEY",
    ),
    "zhipu": ProviderPreset(
        name="zhipu",
        base_url="https://open.bigmodel.cn/api/paas/v4",
        default_model="glm-4-flash",
        key_env="ZHIPU_API_KEY",
    ),
    "openai": ProviderPreset(
        name="openai",
        base_url="https://api.openai.com/v1",
        default_model="gpt-4o-mini",
        key_env="OPENAI_API_KEY",
    ),
}

# 未知供应商 / 自建网关时的兜底预设，必须由 LLM_BASE_URL + LLM_MODEL 补齐
GENERIC = ProviderPreset(
    name="custom",
    base_url="",
    default_model="",
    key_env="LLM_API_KEY",
)


@dataclass(frozen=True)
class ResolvedProvider:
    """预设与显式覆盖合并后的结果。"""

    name: str
    base_url: str
    model: str
    key_env: str
    supports_tools: bool
    chat_path: str
    is_known: bool


def resolve(
    provider: str,
    base_url_override: str | None = None,
    model_override: str | None = None,
) -> ResolvedProvider:
    """按「显式覆盖 > 供应商预设 > 空」的优先级解析出最终配置。"""
    key = (provider or "").strip().lower()
    preset = PRESETS.get(key)
    is_known = preset is not None
    if preset is None:
        preset = GENERIC

    return ResolvedProvider(
        name=preset.name if is_known else (key or "custom"),
        base_url=(base_url_override or preset.base_url).rstrip("/"),
        model=model_override or preset.default_model,
        key_env=preset.key_env,
        supports_tools=preset.supports_tools,
        chat_path=preset.chat_path,
        is_known=is_known,
    )


def known_providers() -> list[str]:
    """返回内置供应商名，便于文档与自检信息展示。"""
    return sorted(PRESETS)
