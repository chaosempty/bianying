from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, Field
from typing import Literal


ROOT_DIR = Path(__file__).resolve().parents[2]

ENV_PATH = ROOT_DIR / ".env"


class Settings(BaseModel):

    # 千问配置
    DASHSCOPE_API_KEY: str = Field(
        default="",
        repr=False,
    )

    DASHSCOPE_BASE_URL: str = (
        "https://dashscope.aliyuncs.com/compatible-mode/v1"
    )

    QWEN_MODEL: str = "qwen-plus"

    # DeepSeek 配置
    DEEPSEEK_API_KEY: str = Field(
        default="",
        repr=False,
    )


    DEEPSEEK_BASE_URL: str = "https://api.deepseek.com"

    DEEPSEEK_MODEL: str = "deepseek-flash"

    # 默认模型
    DEFAULT_MODEL: Literal["qwen", "deepseek"] = "qwen"

    # 模型参数
    LLM_TEMPERATURE: float = Field(
        default=0.2,
        ge=0,
        le=2,
    )

    LLM_MAX_TOKENS: int = Field(
        default=512,
        ge=1,
        le=8192,
    )

    LLM_TIMEOUT: float = Field(
        default=60,
        gt=0,
    )

    LLM_MAX_RETRIES: int = Field(
        default=2,
        ge=0,
        le=5,
    )

    # 整个请求的估算预算，含工具说明和预留回答。
    CONTEXT_TOKEN_BUDGET: int = Field(default=8192, ge=1024, le=131072)
    AGENT_MAX_TOOL_ROUNDS: int = Field(default=2, ge=1, le=4)
    # 元 / 百万 token。未提供完整费率时保留未知，避免把缺失值算作免费。
    QWEN_INPUT_CNY_PER_M: float | None = Field(None, ge=0, allow_inf_nan=False)
    QWEN_OUTPUT_CNY_PER_M: float | None = Field(None, ge=0, allow_inf_nan=False)
    DEEPSEEK_INPUT_CNY_PER_M: float | None = Field(None, ge=0, allow_inf_nan=False)
    DEEPSEEK_OUTPUT_CNY_PER_M: float | None = Field(None, ge=0, allow_inf_nan=False)
    AUTH_PER_MINUTE: int = Field(20, ge=1)
    WRITES_PER_MINUTE: int = Field(45, ge=1)
    D3_RANKING: Literal["dense", "hybrid", "rerank"] = "dense"

    # 上下文参数
    HISTORY_MESSAGE_LIMIT: int = Field(
        default=6,
        ge=1,
        le=50,
    )

    REPORT_LIMIT: int = Field(
        default=2,
        ge=1,
        le=10,
    )

    MEMORY_VECTOR_ENABLED: bool = True
    REDIS_ENABLED: bool = False
    REDIS_PORT: int = Field(default=16379, ge=1, le=65535)
    MEMORY_TTL_SECONDS: int = Field(default=1800, ge=1, le=86400)


def load_settings() -> Settings:
    config = dotenv_values(
        ENV_PATH,
        encoding="utf-8-sig",
        interpolate=False,
    )

    return Settings.model_validate(config)


settings = load_settings()
