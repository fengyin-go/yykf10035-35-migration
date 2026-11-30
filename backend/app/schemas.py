"""通用接口契约；模块字段由领域服务持有，不再为每个模块复制一份模型类。"""
from __future__ import annotations

from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class PageResult(BaseModel, Generic[T]):
    items: list[T]
    total: int
    page: int = 1
    size: int = 20


class ActionResult(BaseModel):
    ok: bool
    message: str
    entry: dict[str, Any] | None = None


class EntryPayload(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    remark: str | None = None
    # 入口上下文：观测登记/审核时用于区分新旧站码入口与操作人。
    station_code: str | None = None
    operator: str | None = None
    submitted_at: str | None = None


class ActionPayload(BaseModel):
    action: str
    remark: str | None = None
    # 从哪个站码入口发起审核；留空时按记录自身最后提交站码判断。
    station_code: str | None = None
    operator: str | None = None
