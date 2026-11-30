<template>
  <div class="app-shell">
    <aside class="app-side">
      <h1 class="app-title">航空气象情报协作台</h1>
      <nav class="nav-list">
        <RouterLink v-for="item in navItems" :key="item.path" :to="item.path" class="nav-item">
          {{ item.label }}
        </RouterLink>
      </nav>
    </aside>
    <main class="app-main">
      <header class="app-head">
        <span class="head-desc">观测站、气象中心和签派员协同采集气象观测数据、编制航线预警报告、发布航班简报并进行情报质量评估与归档。</span>
        <span class="head-user">当前值班：应用开发组</span>
      </header>
      <RouterView />
    </main>
  </div>
</template>

<script setup lang="ts">
const navItems = [{ label: "运营概览", path: "/" }, { label: "观测站点", path: "/station" }, { label: "站码迁移", path: "/station_migration" }, { label: "气象观测", path: "/observation" }, { label: "气象报告", path: "/report" }, { label: "航线预警", path: "/route_alert" }, { label: "航班简报", path: "/flight_briefing" }, { label: "仪器管理", path: "/instrument" }, { label: "数据校准", path: "/calibration" }, { label: "质量评估", path: "/quality" }, { label: "情报归档", path: "/archive" }, { label: "交叉验证", path: "/com_audit" }, { label: "趋势分析", path: "/trend_analysis" }, { label: "特情记录", path: "/incident" }, { label: "值班日志", path: "/shift_log" }, { label: "设备运维", path: "/capacity" }, { label: "数据同步", path: "/data_sync" }, { label: "预警发布", path: "/notification" }, { label: "人员培训", path: "/training" }, { label: "手册维护", path: "/regulation" }, { label: "系统集成", path: "/integration" }, { label: "周期复盘", path: "/review_cycle" }]
</script>
