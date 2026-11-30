# 航空气象情报协作台

观测站、气象中心和签派员协同采集气象观测数据、编制航线预警报告、发布航班简报并进行情报质量评估与归档。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 观测站点 | `station` | 站点 | 站点名称、站点代码、经纬度 |
| 站码迁移 | `station_migration` | 迁移单 | 迁移单号、原站码、新站码、生效时间、回单状态、配置部署 |
| 气象观测 | `observation` | 观测记录 | 观测站点、采集站码、气温、气压 |
| 气象报告 | `report` | 报告单 | 报告类型、发布单位、有效时段 |
| 航线预警 | `route_alert` | 预警单 | 航线编号、预警类型、影响航段 |
| 航班简报 | `flight_briefing` | 简报 | 航班号、起降机场、计划时刻 |
| 仪器管理 | `instrument` | 仪器 | 仪器名称、型号规格、安装位置 |
| 数据校准 | `calibration` | 校准记录 | 校准对象、校准方法、原始数值 |
| 质量评估 | `quality` | 评估记录 | 评估对象、评估标准、数据完整率 |
| 情报归档 | `archive` | 归档记录 | 归档编号、情报类型、原始数据 |
| 交叉验证 | `com_audit` | 验证记录 | 验证对象、对比来源、偏差阈值 |
| 趋势分析 | `trend_analysis` | 分析报告 | 分析对象、分析时段、分析指标 |
| 特情记录 | `incident` | 特情 | 特情类型、发生时间、影响程度 |
| 值班日志 | `shift_log` | 日志 | 值班日期、值班人员、接班人员 |
| 设备运维 | `capacity` | 设备 | 设备名称、所属站点、上次保养 |
| 数据同步 | `data_sync` | 同步记录 | 同步来源、同步对象、同步频率 |
| 预警发布 | `notification` | 发布记录 | 预警内容、发布范围、发布渠道 |
| 人员培训 | `training` | 培训记录 | 培训主题、培训对象、培训日期 |
| 手册维护 | `regulation` | 手册 | 手册名称、版本号、修订日期 |
| 系统集成 | `integration` | 集成记录 | 集成对象、对接协议、数据格式 |
| 周期复盘 | `review_cycle` | 复盘记录 | 复盘周期、覆盖范围、数据准确率 |

## 约定

- 全部模块共享 `frontend/src/views/WorkbenchView.vue` 和一套资源路由。
- 后端各业务模块位于 `backend/app/services/`，业务字段及动作由各服务声明。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 站码迁移（M120 → M212）

迁移映射挂在**站点主键**上，不按站码前缀或站点名称匹配，因此 M120A 与后续新建的同名站
都不会被 M120→M212 的映射覆盖。

- `station` 保留 `原站码` / `历史站码` / `站码变更时间` / `迁移单号`；`station_migration`
  保存原站码、新站码、生效时间、回单和部署状态，构成迁移的历史依据。
- 观测记录用 `采集站码` 保存**最初采集身份**，`最后提交站码` 记录最近一次提交所用站码，
  `站点ID` + 观测时间 + 测量值构成 `采样指纹`（不含站码）。同一份观测无论经新旧哪种站码
  提交都只保留一条，重送只更新提交站码并累计 `重复提交次数`。
- 审核资格由 `ObservationService.review_eligibility` 判定：新码入口可审核本站全部观测；
  旧码入口仅在**迁移回单已确认**且**样本提交于迁移生效前**、且新配置尚未部署时放行。
  新配置部署后旧入口断开，旧码只用于检索存量。
- 迁移办理接口（`/api/cross`）：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/cross/station/migrations` | 列出迁移单 |
| POST | `/api/cross/station/migrations` | 登记迁移单（写历史依据并切换站码） |
| POST | `/api/cross/station/migrations/{id}/receipt` | 观测员登记迁移回单 |
| POST | `/api/cross/station/migrations/{id}/deploy` | 新配置部署，断开旧入口 |
| GET | `/api/cross/station/resolve/{code}` | 新旧站码精确解析到唯一站点 |
| GET | `/api/cross/observation/by-code/{code}` | 按新旧码检索既有记录、采集身份与当班可办范围 |
| GET | `/api/cross/observation/{id}/eligibility` | 查看某条观测能否从指定站码入口审核 |

观测登记/审核可带 `station_code` 指明入口站码，`operator` 指明操作人。

验收脚本（进程内调用，不需起服务）：

```bash
cd backend && .venv/bin/python -I scripts/verify_station_migration.py
```

