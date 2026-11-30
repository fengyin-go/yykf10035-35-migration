"""站码迁移单：只读资源视图。

迁移的写操作（登记/回单/部署）走 ``/api/cross/station/migrations``，
这里只提供通用列表与详情，便于前端按站码追溯历史依据与旧站码。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.station import MIGRATION_MODULE


class StationMigrationService(BaseModuleService):
    MODULE = MIGRATION_MODULE
    ENTITY = "站码迁移单"
    LIST_FIELDS = ["迁移单号", "站点名称", "原站码", "新站码", "生效时间",
                   "回单状态", "回单人", "配置部署", "旧站码", "备注说明"]
    REQUIRED_FIELDS: list[str] = []
    STATUS_ORDER = ["待回单", "已回单", "已驳回"]
    ACTION_RULES: dict[str, str] = {}
    NEGATIVE_ACTIONS: list[str] = []

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = super().get_entry(entry_id)
        if entry is None:
            return None
        # 旧站码只是原站码的展示别名，兼容前端按旧码检索。
        entry.setdefault("旧站码", entry.get("原站码"))
        return entry

    def list_entries(
        self,
        *,
        filters: dict[str, str] | None = None,
        keyword: str | None = None,
        status: str | None = None,
        page: int = 1,
        size: int = 20,
    ) -> tuple[list[dict[str, Any]], int]:
        filters = dict(filters or {})
        legacy = filters.pop("旧站码", None)
        code = filters.pop("原站码", None)
        rows = list(super().list_entries(
            filters={}, keyword=None, status=status, page=1, size=1_000_000)[0])
        if legacy:
            rows = [row for row in rows
                    if str(legacy).casefold() in str(row.get("原站码", "")).casefold()
                    or str(legacy).casefold() in str(row.get("新站码", "")).casefold()]
        if code:
            rows = [row for row in rows if str(code).casefold() in str(row.get("原站码", "")).casefold()]
        for field, expected in filters.items():
            if field in self.LIST_FIELDS:
                rows = [row for row in rows
                        if expected.casefold() in str(row.get(field, "")).casefold()]
        if keyword:
            rows = [row for row in rows
                    if keyword.casefold() in str(row.get("迁移单号", "")).casefold()
                    or keyword.casefold() in str(row.get("原站码", "")).casefold()
                    or keyword.casefold() in str(row.get("新站码", "")).casefold()]
        total = len(rows)
        start = (page - 1) * size
        items = [{**row, "旧站码": row.get("原站码")} for row in rows[start:start + size]]
        return items, total

    def create_entry(self, values: dict[str, Any], context: dict[str, Any] | None = None):
        return None, ["站码迁移单请在跨模块接口 /api/cross/station/migrations 办理"]

    def run_action(self, entry_id: int, action: str, context: dict[str, Any] | None = None):
        return None, "站码迁移单的动作请在跨模块接口办理（回单/部署）"
