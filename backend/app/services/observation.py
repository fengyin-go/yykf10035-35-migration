"""气象观测领域服务：观测数据采集、异常检测与站码迁移联动。

站码迁移下观测记录的身份约定：

* ``观测站点`` / ``采集站码``：样本**最初**采集时使用的站码，迁移后不再改写，
  因此迁移前已审核的观测仍能按原站码检索并还原采集身份。
* ``站点ID``：样本归属的物理观测站，是跨站码去重、审核资格判断的主键。
* ``最后提交站码``：最近一次提交该样本所用站码；同一份样本从 M120 改由
  M212 重送时会更新它，但不会新增采样。
* ``采样指纹``：站点ID + 观测时间 + 各测量值，不包含站码；因此同一份观测
  无论经新旧哪种站码提交，都只保留一条。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from app.services.base import BaseModuleService
from app.services.station import StationService, parse_datetime
from app.store import store

_MEASURE_FIELDS = ["气温", "气压", "能见度", "风速风向", "云底高度"]


def _norm_code(value: Any) -> str:
    return " ".join(str(value if value is not None else "").split()).casefold()


def _norm_measure(value: Any) -> str:
    text = "" if value is None else str(value).strip()
    if not text:
        return ""
    try:
        number = float(text)
    except (TypeError, ValueError):
        return text.casefold()
    return f"{number:.6f}".rstrip("0").rstrip(".")


def _norm_time(value: Any) -> str:
    moment = parse_datetime(value)
    if moment is not None:
        return moment.strftime("%Y-%m-%d %H:%M")
    return " ".join(str(value or "").split())


class ObservationService(BaseModuleService):
    MODULE = "observation"
    ENTITY = "观测记录"
    OPERATION_TERM = "审核记录"
    LIST_FIELDS = ["观测站点", "采集站码", "气温", "气压", "能见度", "风速风向", "云底高度", "观测时间", "备注说明"]
    REQUIRED_FIELDS = ["观测站点", "气温", "气压"]
    STATUS_ORDER = ["草稿", "待审核", "已审核", "已封存"]
    ACTION_RULES = {"审核记录": "已审核", "标注异常": "草稿", "封存归档": "已封存"}
    NEGATIVE_ACTIONS = ["标注异常"]

    def __init__(self) -> None:
        self.stations = StationService()

    # ------------------------------------------------------------ 样本身份
    def _station_key(self, row: dict[str, Any]) -> str:
        station_id = row.get("站点ID")
        if station_id not in (None, ""):
            return f"station:{int(station_id)}"
        return f"code:{_norm_code(row.get('采集站码') or row.get('观测站点'))}"

    def sample_fingerprint(self, station_key: str, values: dict[str, Any]) -> str:
        parts = [station_key, _norm_time(values.get("观测时间"))]
        parts.extend(_norm_measure(values.get(field)) for field in _MEASURE_FIELDS)
        return "|".join(parts)

    def entry_fingerprint(self, row: dict[str, Any]) -> str:
        return self.sample_fingerprint(self._station_key(row), row)

    def find_same_sample(self, station_key: str, values: dict[str, Any]) -> dict[str, Any] | None:
        """按站点身份 + 观测时间 + 测量值查找既有样本，跨新旧站码同样命中。"""
        fingerprint = self.sample_fingerprint(station_key, values)
        for row in store.rows(self.MODULE):
            if self.entry_fingerprint(row) == fingerprint:
                return row
        return None

    # -------------------------------------------------------------- 采集登记
    def submit_entry(
        self,
        values: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        missing = [
            field for field in self.REQUIRED_FIELDS
            if not str(values.get(field) or "").strip()
        ]
        if missing:
            return None, f"缺少必填字段：{'、'.join(missing)}"

        code = str(values.get("观测站点") or "").strip()
        resolved = self.stations.resolve_station(code)
        now_text = datetime.now().strftime("%Y-%m-%d %H:%M")
        submit_time = str(values.get("提交时间") or now_text).strip()
        station_id = resolved["station_id"] if resolved else None
        station_key = f"station:{station_id}" if station_id is not None else f"code:{_norm_code(code)}"

        if resolved is not None and resolved["matched_by"] == "legacy":
            migration = resolved["migration"]
            new_code = (migration or {}).get("新站码") or resolved["station"].get("站点代码", "")
            deployed = (migration or {}).get("配置部署") == "已部署"
            if migration is not None and deployed:
                return None, (
                    f"站码 {code} 的旧入口已在新配置部署时断开，"
                    f"请改用 {new_code} 提交观测"
                )

        # 同一份观测重复提交（含新旧两种站码）只保留既有的一条采样。
        self.backfill_identities()
        existing = self.find_same_sample(station_key, values)
        if existing is not None:
            self._mark_resubmission(existing, code, submit_time)
            existing["登记提示"] = (
                f"重复提交：已合并到既有采样 #{existing['id']}，"
                f"不新增采样（采集站码仍为 {existing.get('采集站码')}）"
            )
            return existing, None

        rows = store.rows(self.MODULE)
        entry: dict[str, Any] = {
            "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
        }
        for field in self.LIST_FIELDS:
            if field in ("采集站码",):
                continue
            entry[field] = values.get(field)
        entry["观测站点"] = code
        entry["采集站码"] = code
        entry["站点ID"] = station_id
        entry["提交站码"] = code
        entry["最后提交站码"] = code
        entry["提交时间"] = submit_time
        entry["重复提交站码"] = []
        entry["重复提交次数"] = 0
        entry["采样指纹"] = self.sample_fingerprint(station_key, values)
        entry["status"] = self.STATUS_ORDER[0]
        entry["pending"] = True
        entry["abnormal"] = False
        rows.append(entry)
        return entry, None

    def _mark_resubmission(self, entry: dict[str, Any], code: str, submit_time: str) -> None:
        entry["最后提交站码"] = code
        entry["最近提交时间"] = submit_time
        repeats = entry.get("重复提交站码")
        if not isinstance(repeats, list):
            repeats = []
        if all(_norm_code(code) != _norm_code(item) for item in repeats):
            repeats.append(code)
        entry["重复提交站码"] = repeats
        entry["重复提交次数"] = int(entry.get("重复提交次数") or 0) + 1
        entry["去重命中"] = True

    def create_entry(
        self,
        values: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, list[str]]:
        """观测登记统一走样本身份判定：旧入口断开、重复提交去重都在这里收敛。"""
        merged = dict(values)
        if context and context.get("operator") and not merged.get("登记人"):
            merged["登记人"] = context["operator"]
        entry, error = self.submit_entry(merged, context)
        if entry is None:
            return None, [error or "观测登记失败"]
        return entry, []

    # ------------------------------------------------------------ 审核资格
    def review_eligibility(
        self,
        entry: dict[str, Any] | None,
        entry_code: str | None = None,
    ) -> dict[str, Any]:
        """判断某条观测能否从指定入口站码直接审核。

        返回值始终包含 ``allowed`` / ``reason`` / ``entry_code`` / ``station_id``，
        便于接口和前端直接展示。规则：

        1. 当前站码入口：允许（状态允许时）。
        2. 历史站码入口、样本提交于迁移生效前：仅在迁移回单已确认时允许；
           回单待确认/已驳回一律拒绝。
        3. 历史站码入口、样本提交于迁移生效后：旧入口已断开，拒绝。
        4. 入口站码属于别的站点（如相邻的 M120A）：拒绝，迁移映射只属于具体观测站。
        """
        if entry is None:
            return {"allowed": False, "reason": "观测记录不存在", "entry_code": entry_code,
                    "station_id": None, "receipt_state": None}

        code = str(entry_code or entry.get("最后提交站码") or entry.get("采集站码")
                   or entry.get("观测站点") or "").strip()
        station_id = entry.get("站点ID")
        if station_id in (None, ""):
            resolved_entry = self.stations.resolve_station(
                str(entry.get("采集站码") or entry.get("观测站点") or "")
            )
            station_id = resolved_entry["station_id"] if resolved_entry else None

        base: dict[str, Any] = {
            "entry_id": entry.get("id"),
            "entry_code": code,
            "station_id": station_id,
            "status": entry.get("status"),
            "receipt_state": None,
        }

        if entry.get("status") in ("已审核", "已封存"):
            return {**base, "allowed": False, "reason": f"观测已处于{entry.get('status')}状态"}

        resolved = self.stations.resolve_station(code)
        if resolved is None:
            # 未登记站码维持原有宽松行为，但不享有迁移资格。
            return {**base, "allowed": True, "reason": "未登记站码，按普通观测审核"}
        if station_id not in (None, "") and int(resolved["station_id"]) != int(station_id):
            return {
                **base,
                "allowed": False,
                "reason": (
                    f"站码 {code} 属于站点 {resolved['station'].get('站点名称', resolved['station_id'])}，"
                    f"不能审核站点 {station_id} 的观测；站码迁移映射只属于具体观测站"
                ),
            }
        if resolved["matched_by"] == "current":
            return {**base, "allowed": True, "reason": f"当前站码 {code} 入口可直接审核"}

        migration = resolved["migration"]
        if migration is None:
            return {
                **base,
                "allowed": False,
                "reason": f"站码 {code} 为历史站码，但缺少迁移依据，不能从旧入口审核",
            }

        receipt_state = migration.get("回单状态") or "待回单"
        base["migration_id"] = migration.get("id")
        base["migration_no"] = migration.get("迁移单号")
        base["receipt_state"] = receipt_state
        new_code = migration.get("新站码") or resolved["station"].get("站点代码", "")

        submitted_at = parse_datetime(
            entry.get("提交时间") or entry.get("观测时间") or entry.get("最近提交时间")
        )
        effective_at = parse_datetime(migration.get("生效时间"))
        if submitted_at and effective_at and submitted_at >= effective_at:
            return {
                **base,
                "allowed": False,
                "reason": f"样本提交于迁移生效后，旧入口 {code} 已断开，请改用 {new_code}",
            }

        if receipt_state != "已回单":
            return {
                **base,
                "allowed": False,
                "reason": (
                    f"站码迁移回单尚未确认（{receipt_state}），"
                    f"不能从旧入口 {code} 直接审核迁移前的观测"
                ),
            }
        if migration.get("配置部署") == "已部署":
            return {
                **base,
                "allowed": False,
                "reason": (
                    f"新配置已部署、旧入口 {code} 已断开；迁移前观测请改用 {new_code} 审核"
                ),
            }
        return {
            **base,
            "allowed": True,
            "reason": f"迁移回单已确认，可从旧入口 {code} 审核迁移前的观测",
        }

    # ---------------------------------------------------------------- 动作
    def run_action(
        self,
        entry_id: int,
        action: str,
        context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
        if action not in self.ACTION_RULES:
            return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

        if action == "审核记录":
            context = context or {}
            eligibility = self.review_eligibility(
                entry, context.get("station_code") or context.get("entry_code")
            )
            if not eligibility["allowed"]:
                return None, f"不能审核：{eligibility['reason']}"
            entry["审核站码"] = eligibility["entry_code"]
            entry["审核人"] = context.get("operator") or "气象中心"

        updated, message = super().run_action(entry_id, action, context=context)
        if updated is not None and action == "审核记录":
            message = f"{self.ENTITY}已审核（入口站码 {updated.get('审核站码')}）"
        return updated, message

    # ------------------------------------------------------------ 存量回填
    def backfill_identities(self) -> int:
        """给存量观测补齐采集身份字段，保证迁移前后都能还原"最初采集站码"。

        幂等：已有 ``采集站码`` / ``站点ID`` / ``采样指纹`` 的记录不会被覆盖。
        """
        touched = 0
        for row in store.rows(self.MODULE):
            changed = False
            capture = str(row.get("采集站码") or row.get("观测站点") or "").strip()
            if not row.get("采集站码"):
                row["采集站码"] = capture
                changed = True
            if row.get("站点ID") in (None, ""):
                resolved = self.stations.resolve_station(capture)
                row["站点ID"] = resolved["station_id"] if resolved else None
                changed = True
            if not row.get("提交站码"):
                row["提交站码"] = capture
                changed = True
            if not row.get("最后提交站码"):
                row["最后提交站码"] = row.get("提交站码") or capture
                changed = True
            if not row.get("提交时间"):
                row["提交时间"] = row.get("观测时间")
                changed = True
            if not row.get("采样指纹"):
                row["采样指纹"] = self.entry_fingerprint(row)
                changed = True
            if "重复提交站码" not in row:
                row["重复提交站码"] = []
                row["重复提交次数"] = 0
                changed = True
            if changed:
                touched += 1
        return touched

    # ------------------------------------------------------------ 既有查询
    def detect_anomalies(self, entry_id: int) -> dict[str, Any]:
        """对单条观测记录做异常检测：气温超出[-60,60]℃、气压超出[800,1100]hPa、能见度<0。"""
        entry = self.get_entry(entry_id)
        if entry is None:
            return {"has_anomaly": False, "reasons": [], "entry_id": entry_id}
        reasons: list[str] = []
        try:
            temp = float(entry.get("气温", 0))
            if temp < -60 or temp > 60:
                reasons.append(f"气温{temp}℃超出合理范围[-60,60]")
        except (ValueError, TypeError):
            reasons.append("气温值无法解析")
        try:
            pressure = float(entry.get("气压", 0))
            if pressure < 800 or pressure > 1100:
                reasons.append(f"气压{pressure}hPa超出合理范围[800,1100]")
        except (ValueError, TypeError):
            reasons.append("气压值无法解析")
        try:
            visibility = float(entry.get("能见度", 0))
            if visibility < 0:
                reasons.append(f"能见度{visibility}为负值")
        except (ValueError, TypeError):
            reasons.append("能见度值无法解析")
        return {
            "has_anomaly": len(reasons) > 0,
            "reasons": reasons,
            "entry_id": entry_id,
        }

    def scan_all_anomalies(self) -> list[dict[str, Any]]:
        """扫描所有观测记录，返回异常清单，供质量评估引用。"""
        results = []
        for row in store.rows(self.MODULE):
            anomaly = self.detect_anomalies(row["id"])
            if anomaly["has_anomaly"]:
                results.append(anomaly)
        return results

    def get_obs_stats_for_station(self, station_code: str) -> dict[str, Any]:
        """计算指定站点（支持历史站码）的观测统计，供趋势分析和质量评估使用。"""
        records = self.get_observations_by_station(station_code)
        temps = []
        pressures = []
        visibilities = []
        for r in records:
            try:
                temps.append(float(r.get("气温", 0)))
            except (ValueError, TypeError):
                pass
            try:
                pressures.append(float(r.get("气压", 0)))
            except (ValueError, TypeError):
                pass
            try:
                visibilities.append(float(r.get("能见度", 0)))
            except (ValueError, TypeError):
                pass
        return {
            "station_code": station_code,
            "record_count": len(records),
            "avg_temp": round(sum(temps) / len(temps), 2) if temps else None,
            "avg_pressure": round(sum(pressures) / len(pressures), 2) if pressures else None,
            "avg_visibility": round(sum(visibilities) / len(visibilities), 2) if visibilities else None,
        }

    def tag_for_calibration(self, station_code: str) -> list[dict[str, Any]]:
        """标记需要校准的观测记录（统计偏离超过阈值），返回建议校准清单。"""
        stats = self.get_obs_stats_for_station(station_code)
        needs_cal = []
        for row in self.get_observations_by_station(station_code):
            try:
                temp = float(row.get("气温", 0))
                if stats.get("avg_temp") and abs(temp - stats["avg_temp"]) > 10:
                    needs_cal.append({"entry_id": row["id"], "station": station_code,
                                      "metric": "气温", "value": temp, "avg": stats["avg_temp"]})
            except (ValueError, TypeError):
                pass
            try:
                pressure = float(row.get("气压", 0))
                if stats.get("avg_pressure") and abs(pressure - stats["avg_pressure"]) > 50:
                    needs_cal.append({"entry_id": row["id"], "station": station_code,
                                      "metric": "气压", "value": pressure, "avg": stats["avg_pressure"]})
            except (ValueError, TypeError):
                pass
        return needs_cal

    def get_observations_by_station(self, station_code: str) -> list[dict[str, Any]]:
        """获取指定站点（支持历史站码）的所有观测记录，供校准、趋势分析使用。"""
        resolved = self.stations.resolve_station(station_code)
        if resolved is None:
            return [
                row for row in store.rows(self.MODULE)
                if row.get("观测站点") == station_code
            ]
        station_id = resolved["station_id"]
        if resolved["matched_by"] == "current":
            return [
                row for row in store.rows(self.MODULE)
                if row.get("站点ID") == station_id
                or (row.get("站点ID") in (None, "")
                    and _norm_code(row.get("采集站码") or row.get("观测站点"))
                    in {_norm_code(code) for code in self.stations.codes_for_station(station_id)})
            ]
        return [
            row for row in store.rows(self.MODULE)
            if row.get("站点ID") == station_id
            and _norm_code(row.get("采集站码") or row.get("观测站点")) == _norm_code(station_code)
        ]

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
        station_filter = filters.pop("观测站点", None)
        rows = list(store.rows(self.MODULE))
        if station_filter:
            rows = self._filter_by_station_code(rows, station_filter)
        capture_filter = filters.pop("采集站码", None)
        if capture_filter:
            rows = [row for row in rows
                    if _norm_code(capture_filter) in {
                        _norm_code(row.get("采集站码")),
                        _norm_code(row.get("观测站点")),
                    } or capture_filter.strip() in str(row.get("采集站码", ""))]
        for field, expected in filters.items():
            if field in self.LIST_FIELDS:
                rows = [
                    row for row in rows
                    if str(expected).casefold() in str(row.get(field, "")).casefold()
                ]
        if keyword and self.LIST_FIELDS:
            rows = [
                row for row in rows
                if keyword.casefold() in str(row.get("观测站点", "")).casefold()
                or keyword.casefold() in str(row.get("采集站码", "")).casefold()
            ]
        if status:
            rows = [row for row in rows if row.get("status") == status]
        total = len(rows)
        start = (page - 1) * size
        return rows[start:start + size], total

    def _filter_by_station_code(
        self, rows: list[dict[str, Any]], code: str
    ) -> list[dict[str, Any]]:
        resolved = self.stations.resolve_station(code)
        if resolved is None:
            return [row for row in rows if str(code).casefold() in str(row.get("观测站点", "")).casefold()]
        station_id = resolved["station_id"]
        if resolved["matched_by"] == "current":
            # 新站码可检索该站全部历史（含迁移前采集的样本）。
            return [
                row for row in rows
                if row.get("站点ID") == station_id
                or (row.get("站点ID") in (None, "")
                    and _norm_code(row.get("观测站点")) == _norm_code(code))
            ]
        # 历史站码只检索最初以该站码采集的存量记录。
        return [
            row for row in rows
            if row.get("站点ID") == station_id
            and _norm_code(row.get("采集站码") or row.get("观测站点")) == _norm_code(code)
        ]

    # ------------------------------------------------------------ 迁移视图
    def observations_by_code(self, code: str) -> dict[str, Any]:
        """按新码或旧码查看既有记录、采集身份与当班可办范围。"""
        resolved = self.stations.resolve_station(code)
        records = self.list_entries(filters={"观测站点": code}, page=1, size=100000)[0]
        if resolved is None:
            return {
                "code": code,
                "known_station": False,
                "records": records,
                "reviewable": [],
            }
        station = resolved["station"]
        codes = self.stations.codes_for_station(station["id"])
        reviewable = [
            {
                "entry_id": row["id"],
                "采集站码": row.get("采集站码"),
                "最后提交站码": row.get("最后提交站码"),
                **self.review_eligibility(row, code),
            }
            for row in records
            if row.get("status") not in ("已审核", "已封存")
        ]
        return {
            "code": code,
            "known_station": True,
            "matched_by": resolved["matched_by"],
            "station_id": resolved["station_id"],
            "station_name": station.get("站点名称"),
            "current_code": station.get("站点代码"),
            "codes": codes,
            "operation_scope": (
                "当前站码：可办理本站全部观测（含迁移前历史）"
                if resolved["matched_by"] == "current"
                else "历史站码：只读检索迁移前采集的存量观测，旧入口能否审核由迁移回单决定"
            ),
            "records": records,
            "reviewable": reviewable,
            "migration": resolved["migration"],
        }
