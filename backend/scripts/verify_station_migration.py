"""站码迁移验收脚本：直接对 FastAPI 应用做进程内调用，不需要起 uvicorn。

运行：cd backend && .venv/bin/python -I scripts/verify_station_migration.py

覆盖场景：
1. 迁移单保存 M120→M212 的历史依据与旧站码；
2. 回单前旧入口不能直接审核 9:00 迁移前观测，新码入口可以；
3. 回单确认后旧入口放行；新配置部署后旧入口断开；
4. 部署后旧码提交新样本被拒绝，M212 重送原样本不新增采样；
5. 重复提交（含跨新旧码）只保留一条；
6. M120A / 新建同名站不被 M120→M212 映射带走；
7. 迁移前已审核观测仍可按原站码检索并还原采集身份。
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import SERVICES  # noqa: E402
from app.store import store  # noqa: E402

stations = SERVICES["station"]
observations = SERVICES["observation"]
obs_rows = store.rows("observation")

failures: list[str] = []


def check(name: str, condition: bool, detail: str = "") -> None:
    print(f"[{'PASS' if condition else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))
    if not condition:
        failures.append(name)


# ---------------------------------------------------------------- 1 历史依据
migration = stations.list_migrations(6)[0]
check("迁移单保留原站码 M120 与新站码 M212",
      migration["原站码"] == "M120" and migration["新站码"] == "M212")
check("迁移单记录生效时间 09:05", migration["生效时间"] == "2026-11-30 09:05")
station6 = stations.get_station_by_id(6)
check("站点当前站码已是 M212、原站码保留 M120",
      station6["站点代码"] == "M212" and station6["原站码"] == "M120")
check("站点历史站码可枚举 M120/M212",
      set(stations.codes_for_station(6)) == {"M120", "M212"})

# ---------------------------------------------- 2 回单前旧入口不能审核 9:00
pending_entry = observations.get_entry(8)
elig_old = observations.review_eligibility(pending_entry, "M120")
check("回单前旧入口审核 9:00 观测被拒绝", elig_old["allowed"] is False, elig_old["reason"])
elig_new = observations.review_eligibility(pending_entry, "M212")
check("新码 M212 入口可直接审核 9:00 观测", elig_new["allowed"] is True, elig_new["reason"])

acted, msg = observations.run_action(8, "审核记录", {"station_code": "M120", "operator": "观测员甲"})
check("回单前执行审核动作确实返回失败", acted is None, msg)

# ------------------------------------------------------------ 3 回单与部署
migration, _ = stations.record_receipt(1, accepted=True, operator="观测员甲")
check("迁移回单状态为已回单", migration["回单状态"] == "已回单")
elig_old = observations.review_eligibility(observations.get_entry(8), "M120")
check("回单后旧入口可审核迁移前观测", elig_old["allowed"] is True, elig_old["reason"])
acted, msg = observations.run_action(8, "审核记录", {"station_code": "M120", "operator": "观测员甲"})
check("回单后旧入口审核成功并记录审核站码",
      acted is not None and acted.get("审核站码") == "M120", msg)

migration, _ = stations.deploy_migration(1, deployed=True)
check("新配置部署后旧入口标记已断开", migration["旧入口"] == "已断开")

# ---------------------------------------------- 4 部署后旧码提交断开 + 重送
blocked, error = observations.submit_entry(
    {"观测站点": "M120", "气温": "10.0", "气压": "874.2", "观测时间": "2026-11-30 10:00"},
    {"station_code": "M120"},
)
check("部署后 M120 提交新观测被拒绝", blocked is None, error or "")

count_before = len(obs_rows)
merged, error = observations.submit_entry(
    {"观测站点": "M212", "气温": "9.8", "气压": "874.5", "能见度": "6000",
     "风速风向": "7.3", "云底高度": "900", "观测时间": "2026-11-30 09:00",
     "提交时间": "2026-11-30 09:06"},
    {"station_code": "M212"},
)
check("M212 重送 9:00 原样本登记成功", merged is not None, error or "")
check("重送未新增采样", len(obs_rows) == count_before, f"{count_before}→{len(obs_rows)}")
check("重送合并到既有样本 #8", merged is not None and int(merged["id"]) == 8)
check("重复提交记录了 M212", merged is not None and "M212" in merged.get("重复提交站码", []))
check("采集站码仍是最初的 M120", merged is not None and merged.get("采集站码") == "M120")

# ------------------------------------------------------------ 5 重复提交去重
again, _ = observations.submit_entry(
    {"观测站点": "M212", "气温": "9.80", "气压": "0874.50", "能见度": "6000.0",
     "风速风向": "7.30", "云底高度": "900", "观测时间": "2026-11-30 09:00"},
    {"station_code": "M212"},
)
check("同份观测再次提交仍不新增采样", len(obs_rows) == count_before)
check("数值格式化差异不影响去重", again is not None and int(again["id"]) == 8)

# ---------------------------------------------- 6 M120A / 新建同名站不纳入映射
resolved_a = stations.resolve_station("M120A")
check("M120A 解析为独立站点", resolved_a is not None and resolved_a["station_id"] == 7)
check("M120A 不继承 M120→M212 映射",
      resolved_a is not None and resolved_a["migration"] is None
      and resolved_a["station"].get("原站码") in (None, ""))

new_station, errors = stations.create_entry(
    {"站点名称": "银川河东观测站", "站点代码": "M300", "经纬度": "106.00E,38.00N"}
)
check("允许新建同名站（名称不参与迁移）", new_station is not None, ";".join(errors))
resolved_new = stations.resolve_station("M300")
check("新建同名站有独立主键且无迁移映射",
      resolved_new is not None and resolved_new["station_id"] != 6
      and resolved_new["migration"] is None)
check("新建同名站的站码集合只有自己",
      resolved_new is not None and stations.codes_for_station(resolved_new["station_id"]) == ["M300"])

conflict, errors = stations.create_entry(
    {"站点名称": "重复", "站点代码": "M212", "经纬度": "1E,1N"}
)
check("用已迁移新码重复建站被拒绝", conflict is None, ";".join(errors))
conflict, errors = stations.create_entry(
    {"站点名称": "重复", "站点代码": "M120", "经纬度": "1E,1N"}
)
check("用历史站码重复建站被拒绝", conflict is None, ";".join(errors))

other_entry, _ = observations.submit_entry(
    {"观测站点": "M300", "气温": "1", "气压": "900", "能见度": "100", "观测时间": "2026-11-30 11:00"},
    {"station_code": "M300"},
)
cross_elig = observations.review_eligibility(other_entry, "M120")
check("M120 入口不能审核新建同名站的观测", cross_elig["allowed"] is False, cross_elig["reason"])

# ---------------------------------------- 7 按新旧两码检索既有记录与采集身份
by_old = observations.observations_by_code("M120")
by_new = observations.observations_by_code("M212")
check("旧码 M120 检索到迁移前存量观测", {row["id"] for row in by_old["records"]} >= {7})
check("新码 M212 检索到同一批历史观测", {row["id"] for row in by_new["records"]} >= {7, 8})
pre_entry = observations.get_entry(7)
check("迁移前已审核观测仍为已审核", pre_entry["status"] == "已审核")
check("迁移前已审核观测保留最初采集站码 M120", pre_entry["采集站码"] == "M120")
check("迁移前已审核观测保留最初审核站码 M120", pre_entry["审核站码"] == "M120")
check("旧码视图标注为历史站码只读范围", by_old["matched_by"] == "legacy")
check("新码视图覆盖本站全部历史", by_new["matched_by"] == "current" and by_new["current_code"] == "M212")

print()
if failures:
    print(f"共 {len(failures)} 项失败：" + "、".join(failures))
    raise SystemExit(1)
print("全部检查通过")
