"""观测站点领域服务：站点管理、站码迁移与站码身份解析。

站码迁移的关键约定：

* 迁移映射挂在**站点主键（id）**上，不按站码前缀、也不按站点名称匹配。
  因此 M120A、或后来新建的同名站都不会被 M120→M212 的映射带走。
* 站点行保留 ``原站码`` / ``历史站码`` / ``站码变更时间``，迁移单本身保留
  原站码、新站码、生效时间和回单状态，作为"数据库保存的历史依据"。
* 旧站码在迁移生效、且新配置部署后不再接收新观测；它只作为检索别名和
  迁移前存量样本的采集身份存在。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

MIGRATION_MODULE = "station_migration"
_DT_FORMATS = ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d")


def parse_datetime(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in _DT_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def _norm(value: Any) -> str:
    return " ".join(str(value if value is not None else "").split()).casefold()


def _split_codes(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        return [str(item).strip() for item in value if str(item).strip()]
    return [item.strip() for item in str(value or "").split(",") if item.strip()]


class StationService(BaseModuleService):
    MODULE = "station"
    ENTITY = "站点"
    OPERATION_TERM = "确认投用"
    LIST_FIELDS = ["站点名称", "站点代码", "经纬度", "海拔高度", "所属区域", "建站日期", "运行状态", "备注说明"]
    REQUIRED_FIELDS = ["站点名称", "站点代码", "经纬度"]
    STATUS_ORDER = ["草稿", "待确认", "已投用", "已停用"]
    ACTION_RULES = {"确认投用": "已投用", "暂停观测": "已停用", "恢复运行": "已投用"}
    NEGATIVE_ACTIONS = []
    # 只用于检索/展示的迁移字段：不进入登记表单，但允许作为列表筛选键。
    EXTRA_FILTER_FIELDS = ["原站码", "历史站码", "站码变更时间", "迁移单号"]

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
        rows = list(store.rows(self.MODULE))
        code_filter = filters.pop("站点代码", None)
        if code_filter:
            resolved = self.resolve_station(code_filter)
            if resolved is not None:
                # 新旧站码都能命中同一个站点；不做前缀匹配，M120A 不会混入。
                rows = [row for row in rows if int(row.get("id", 0)) == resolved["station_id"]]
            else:
                rows = [
                    row for row in rows
                    if code_filter.casefold() in str(row.get("站点代码", "")).casefold()
                ]
        for field, expected in filters.items():
            if field not in self.LIST_FIELDS and field not in self.EXTRA_FILTER_FIELDS:
                continue
            if field in ("历史站码", "原站码"):
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
            else:
                rows = [
                    row for row in rows
                    if expected.casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword:
            rows = [
                row for row in rows
                if keyword.casefold() in str(row.get("站点名称", "")).casefold()
                or keyword.casefold() in str(row.get("站点代码", "")).casefold()
                or keyword.casefold() in str(row.get("历史站码", "")).casefold()
            ]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total


    # ---------------------------------------------------------------- 基础查询
    def get_active_stations(self) -> list[dict[str, Any]]:
        """返回所有已投用的观测站点，供下游模块（观测、仪器、设备）引用。"""
        return [
            row for row in store.rows(self.MODULE)
            if row.get("status") == "已投用"
        ]

    def get_station_by_code(self, code: str) -> dict[str, Any] | None:
        """按当前站点代码查找站点（不解析历史别名）。"""
        target = _norm(code)
        if not target:
            return None
        for row in store.rows(self.MODULE):
            if _norm(row.get("站点代码")) == target:
                return row
        return None

    def get_station_by_id(self, station_id: int | str | None) -> dict[str, Any] | None:
        try:
            wanted = int(station_id)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None
        return store.find(self.MODULE, wanted)

    def list_station_codes(self) -> list[str]:
        """列出所有当前站点代码，供观测记录和仪器管理下拉选择。"""
        return [row.get("站点代码", "") for row in store.rows(self.MODULE)]

    def get_station_altitude(self, code: str) -> float | None:
        """获取指定站点的海拔高度（米），供校准服务做气压修正。"""
        station = self.get_station_by_code(code)
        if station:
            try:
                return float(station.get("海拔高度", 0))
            except (ValueError, TypeError):
                return None
        return None

    def station_coverage_by_region(self) -> dict[str, int]:
        """按区域统计站点覆盖数，供趋势分析判断区域覆盖是否完整。"""
        regions: dict[str, int] = {}
        for row in store.rows(self.MODULE):
            region = row.get("所属区域", "未分类")
            regions[region] = regions.get(region, 0) + 1
        return regions

    # ------------------------------------------------------------ 迁移单查询
    def list_migrations(self, station_id: int | None = None) -> list[dict[str, Any]]:
        rows = store.rows(MIGRATION_MODULE)
        if station_id is None:
            return list(rows)
        return [row for row in rows if int(row.get("站点ID") or 0) == int(station_id)]

    def get_migration(self, migration_id: int) -> dict[str, Any] | None:
        return store.find(MIGRATION_MODULE, migration_id)

    def current_station_code(self, station: dict[str, Any] | None) -> str:
        return str((station or {}).get("站点代码") or "")

    def codes_for_station(self, station_id: int | str | None) -> list[str]:
        """返回站点当前站码 + 全部历史站码（按迁移单与历史站码字段汇总）。"""
        station = self.get_station_by_id(station_id)
        if station is None:
            return []
        codes: list[str] = []

        def _add(code: Any) -> None:
            text = str(code or "").strip()
            if text and all(_norm(text) != _norm(item) for item in codes):
                codes.append(text)

        _add(station.get("站点代码"))
        _add(station.get("原站码"))
        for code in _split_codes(station.get("历史站码")):
            _add(code)
        for migration in self.list_migrations(int(station["id"])):
            _add(migration.get("原站码"))
            _add(migration.get("新站码"))
        return codes

    def migration_for_legacy_code(
        self, station_id: int | str | None, code: str
    ) -> dict[str, Any] | None:
        """找到把 ``code`` 换成新站码的那张迁移单（同一站点内精确匹配）。"""
        target = _norm(code)
        if not target:
            return None
        matches = [
            row for row in self.list_migrations(station_id)
            if _norm(row.get("原站码")) == target
        ]
        if not matches:
            return None
        return max(matches, key=lambda row: parse_datetime(row.get("生效时间")) or datetime.min)

    def resolve_station(self, code: str) -> dict[str, Any] | None:
        """把当前站码或历史站码解析到唯一站点。

        只做**精确**站码匹配，绝不做前缀匹配——这是 M120A 不会被并入
        M120→M212 映射的根本原因。
        """
        target = _norm(code)
        if not target:
            return None
        for station in store.rows(self.MODULE):
            if _norm(station.get("站点代码")) == target:
                return {
                    "station": station,
                    "station_id": int(station["id"]),
                    "matched_code": str(station.get("站点代码") or ""),
                    "matched_by": "current",
                    "migration": None,
                }
        # 历史站码：以迁移单为主要依据，兼容只写了"历史站码"的存量站点。
        legacy_candidates: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
        for migration in store.rows(MIGRATION_MODULE):
            if _norm(migration.get("原站码")) != target:
                continue
            station = self.get_station_by_id(migration.get("站点ID"))
            if station is not None:
                legacy_candidates.append((station, migration))
        if legacy_candidates:
            station, migration = legacy_candidates[-1]
            return {
                "station": station,
                "station_id": int(station["id"]),
                "matched_code": str(migration.get("原站码") or code),
                "matched_by": "legacy",
                "migration": migration,
            }
        for station in store.rows(self.MODULE):
            if any(_norm(item) == target for item in _split_codes(station.get("历史站码"))):
                return {
                    "station": station,
                    "station_id": int(station["id"]),
                    "matched_code": str(code),
                    "matched_by": "legacy",
                    "migration": None,
                }
        return None

    def is_current_code(self, code: str) -> bool:
        resolved = self.resolve_station(code)
        return bool(resolved and resolved["matched_by"] == "current")

    def create_entry(
        self,
        values: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        """登记新站点：站码必须唯一。

        新建同名站是允许的，但它拥有独立主键，不会被 M120→M212 的映射带走——
        迁移只认"具体观测站"而不是名称。
        """
        code = str(values.get("站点代码") or "").strip()
        if code and self.resolve_station(code) is not None:
            return None, [f"站点代码 {code} 已存在（当前站码或历史站码），不能重复建站"]
        return super().create_entry(values, context=context)


    # -------------------------------------------------------------- 迁移办理
    def migrate_station(
        self,
        station_id: int | str,
        new_code: str,
        old_code: str | None = None,
        effective_at: str | None = None,
        operator: str | None = None,
        migration_no: str | None = None,
        remark: str | None = None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        """登记一张站码迁移单：写历史依据 + 旧站码，并把站点切到新站码。

        返回 ``(迁移单, 错误信息)``。迁移单登记后处于"待回单"，观测员完成
        回单前，旧入口不能直接审核迁移前提交的观测。
        """
        station = self.get_station_by_id(station_id)
        if station is None:
            return None, f"站点 {station_id} 不存在"
        new_code = str(new_code or "").strip()
        current_code = str(station.get("站点代码") or "").strip()
        old_code = str(old_code or current_code).strip()
        if not new_code:
            return None, "缺少新站码"
        if not old_code:
            return None, "缺少原站码"
        if _norm(new_code) == _norm(old_code):
            return None, "新站码与原站码不能相同"
        if _norm(old_code) != _norm(current_code) and all(
            _norm(old_code) != _norm(code) for code in self.codes_for_station(station["id"])
        ):
            return None, f"原站码 {old_code} 不属于站点 {current_code}"

        # 新站码不能被其他站点的当前站码或历史别名占用。
        occupied = self.resolve_station(new_code)
        if occupied is not None and occupied["station_id"] != int(station["id"]):
            return None, (
                f"新站码 {new_code} 已被站点 "
                f"{occupied['station'].get('站点名称', occupied['station_id'])} 占用"
            )
        if occupied is not None and _norm(occupied.get("matched_code")) != _norm(new_code):
            return None, f"新站码 {new_code} 与站点既有别名冲突"

        effective_at = (effective_at or datetime.now().strftime("%Y-%m-%d %H:%M")).strip()
        if parse_datetime(effective_at) is None:
            return None, f"生效时间格式无法识别：{effective_at}"
        if not migration_no:
            seq = len(self.list_migrations()) + 1
            migration_no = f"MIG-{datetime.now().strftime('%Y%m%d')}-{seq:04d}"
        for row in store.rows(MIGRATION_MODULE):
            if _norm(row.get("迁移单号")) == _norm(migration_no):
                return None, f"迁移单号 {migration_no} 已存在"

        rows = store.rows(MIGRATION_MODULE)
        entry: dict[str, Any] = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
            "status": "待回单",
            "pending": True,
            "abnormal": False,
            "迁移单号": migration_no,
            "站点名称": station.get("站点名称", ""),
            "站点ID": int(station["id"]),
            "原站码": old_code,
            "新站码": new_code,
            "生效时间": effective_at,
            "登记时间": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "办理人": operator or "系统",
            "回单状态": "待回单",
            "回单人": "",
            "回单时间": "",
            "配置部署": "未部署",
            "旧入口": "开放",
            "备注说明": remark or f"{old_code} 改用 {new_code}，历史依据随迁移单保存",
        }
        rows.append(entry)

        history = _split_codes(station.get("历史站码"))
        if all(_norm(old_code) != _norm(code) for code in history):
            history.append(old_code)
        station["原站码"] = old_code
        station["历史站码"] = ",".join(history)
        station["站点代码"] = new_code
        station["站码变更时间"] = effective_at
        station["迁移单号"] = migration_no
        station["备注说明"] = (
            f"{station.get('备注说明', '')}；站码迁移 {old_code}→{new_code}（{migration_no}）"
        ).strip("；")
        return entry, None

    def record_receipt(
        self,
        migration_id: int,
        accepted: bool = True,
        operator: str | None = None,
        remark: str | None = None,
        received_at: str | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """登记"站码迁移回单"。

        回单确认后，旧入口才被允许直接审核迁移前提交、尚未审核的观测；
        回单驳回时旧入口保持断开，必须走新站码。
        """
        migration = self.get_migration(migration_id)
        if migration is None:
            return None, f"迁移单 {migration_id} 不存在"
        stamp = received_at or datetime.now().strftime("%Y-%m-%d %H:%M")
        migration["回单状态"] = "已回单" if accepted else "已驳回"
        migration["回单人"] = operator or migration.get("回单人") or "观测员"
        migration["回单时间"] = stamp
        migration["status"] = "已回单" if accepted else "已驳回"
        migration["pending"] = False
        migration["abnormal"] = not accepted
        if remark:
            migration["备注说明"] = f"{migration.get('备注说明', '')}；回单：{remark}"
        return migration, (
            f"迁移单 {migration.get('迁移单号')} 回单已确认" if accepted
            else f"迁移单 {migration.get('迁移单号')} 回单已驳回"
        )

    def deploy_migration(
        self, migration_id: int, deployed: bool = True
    ) -> tuple[dict[str, Any] | None, str]:
        """新配置部署：部署后旧站码入口断开，只能改用新站码提交观测。"""
        migration = self.get_migration(migration_id)
        if migration is None:
            return None, f"迁移单 {migration_id} 不存在"
        migration["配置部署"] = "已部署" if deployed else "未部署"
        migration["旧入口"] = "已断开" if deployed else "开放"
        migration["部署时间"] = datetime.now().strftime("%Y-%m-%d %H:%M") if deployed else ""
        return migration, (
            f"迁移单 {migration.get('迁移单号')} 新配置已部署，旧入口已断开"
            if deployed
            else f"迁移单 {migration.get('迁移单号')} 新配置已回退，旧入口恢复"
        )
