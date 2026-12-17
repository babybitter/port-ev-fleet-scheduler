import { ApiError, NOT_OF_THE_CONTRACT, UNREACHABLE } from "@/shared/api/client";

/** Human-friendly load regime labels (accepts English keys or already-localized Chinese). */
export const LOAD_REGIME_ZH: Record<string, string> = {
  normal: "常规负荷",
  peak: "高峰负荷",
  stress: "压力负荷",
  常态: "常规负荷",
  高峰: "高峰负荷",
  压力: "压力负荷",
};

export function loadRegimeLabel(regime: string): string {
  return LOAD_REGIME_ZH[regime] ?? regime;
}

/** Simulation run status labels (presentation-only; backend enum values stay untouched). */
export const RUN_STATUS_LABEL: Record<string, string> = {
  created: "已创建",
  running: "运行中",
  paused: "已暂停",
  finished: "已完成",
  cancelled: "已取消",
  failed: "运行失败",
};

export function runStatusLabel(status: string): string {
  return RUN_STATUS_LABEL[status] ?? status;
}

/** Background job and evaluation status labels. */
export const JOB_STATUS_LABEL: Record<string, string> = {
  queued: "排队等待中",
  running: "计算中",
  completed: "已完成",
  failed: "执行失败",
  cancelled: "已取消",
  abandoned: "已中止",
};

export function jobStatusLabel(status: string): string {
  return JOB_STATUS_LABEL[status] ?? status;
}

/** Background job operation labels. */
export const JOB_OP_LABEL: Record<string, string> = {
  "run.start": "启动运行",
  "run.advance": "推进调度模拟",
  "run.inject": "注入突发情况",
  "run.observe": "处理异常数据",
  "run.cancel": "取消运行",
  "run.snapshot": "保存进度快照",
};

/** Human-friendly labels for all 5 dispatch policies. */
export const POLICY_LABEL_MAP: Record<string, string> = {
  fcfs_baseline: "先到先服务（基础对照）",
  rolling_heuristic: "20 分钟滚动启发式",
  joint_rolling: "联合滚动调度",
  cpsat_rolling: "CP-SAT 联合优化",
  rl_policy: "强化学习调度（MAPPO）",
};

export function policyLabel(policy: string): string {
  return POLICY_LABEL_MAP[policy] ?? policy;
}

/** Charging optimization algorithm display names. */
export const CHARGING_ALGO_LABEL: Record<string, string> = {
  auto: "自动择优（多算法接力）",
  heuristic: "启发式（最快排充）",
  milp_pulp: "MILP PuLP（电费与削峰优化）",
  cpsat: "OR-Tools CP-SAT（综合约束优化）",
};

export function chargingAlgoLabel(name: string): string {
  return CHARGING_ALGO_LABEL[name] ?? name;
}

/** Charging optimizer capability flag labels. */
export const CHARGING_CAPABILITY_LABEL: Record<string, string> = {
  earliest_available: "最早空闲排充",
  tariff: "分时电价优化",
  tou: "分时电价优化",
  site_power_limit: "站点功率上限控制",
  peak_power: "峰值功率抑制",
  tardiness: "晚点惩罚控制",
  queue_wait: "排队等待优化",
  outages: "停运时段避让",
  bookings: "已有预约避让",
  base_load: "基础负荷叠加",
  reserve_safety: "最低安全电量保障",
  milp: "混合整数规划",
};

/** Config diff field display names (backend returns English top-level keys). */
export const CONFIG_DIFF_FIELD_LABEL: Record<string, string> = {
  stations: "充电站设置",
  chargers: "充电桩清单",
  tariff: "分时电价",
  weights: "目标权重",
  notes: "版本备注",
  shift_length_min: "班次时长",
};

export function configDiffFieldLabel(field: string): string {
  return CONFIG_DIFF_FIELD_LABEL[field] ?? field;
}

/** Disturbance magnitude unit display labels. */
export const DISTURBANCE_UNIT_LABEL: Record<string, string> = {
  charger_count: "台充电桩",
  travel_time_multiplier: "倍通行耗时",
  additional_tasks: "项新增任务",
  vehicle_unavailable: "辆受影响",
};

export function disturbanceUnitLabel(unit: string): string {
  return DISTURBANCE_UNIT_LABEL[unit] ?? unit;
}

/** Rejection reason labels returned by charging optimizers. */
export const REJECTION_REASON_LABEL: Record<string, string> = {
  quality_invalid: "车辆数据异常（已隔离）",
  horizon_exceeded: "可用时间不足",
  energy_infeasible: "当前电量条件无法满足补电需求",
  no_capacity: "充电桩时段或站点功率余量不足",
  timeout: "计算超时未能排入",
};

export function rejectionReasonLabel(reason: string): string {
  return REJECTION_REASON_LABEL[reason] ?? reason;
}

/** Observation receipt field display names. */
export const OBSERVATION_FIELD_LABEL: Record<string, string> = {
  soc_pct: "剩余电量（%）",
  status: "设备状态",
  task_id: "任务编号",
};

/** Audit / command action labels. */
export const COMMAND_ACTION_LABEL: Record<string, string> = {
  "disturbance.inject": "突发情况注入",
  "observation.ingest": "异常数据模拟",
  "run.cancel": "取消运行",
  approve: "采纳方案",
  modify: "调整方案",
  reject: "拒绝方案",
};

/**
 * Convert technical API/network errors into actionable Chinese guidance for end users,
 * while keeping original API client errors and console logs untouched for developers.
 */
export function formatUserError(error: unknown, fallback = "操作未能完成，请稍后重试。"): string {
  if (error instanceof ApiError) {
    if (error.code === UNREACHABLE || error.status === 0) {
      return "暂时无法连接后台服务，请检查服务是否已启动或网络连接是否正常，然后点击重试。";
    }
    if (error.code === "session_required" || error.code === "csrf_rejected") {
      return "当前操作会话已失效，请刷新页面或点击重试以重新建立连接。";
    }
    if (error.code === "rate_limited" || error.status === 429) {
      return "当前请求过于频繁，请稍等片刻后重试。";
    }
    if (
      error.code === NOT_OF_THE_CONTRACT ||
      error.status >= 500 ||
      error.code === "internal_error"
    ) {
      return error.requestId
        ? `后台服务暂时无法完成操作，请稍后重试。如持续出现，请联系管理员（排查编号：${error.requestId}）。`
        : "后台服务暂时无法完成操作，请稍后重试。如持续出现，请联系管理员。";
    }
    if (error.code === "validation_error") {
      const detailText = error.details
        .map((d) => d.message)
        .filter(Boolean)
        .join("；");
      const msg = detailText || error.message;
      return `提交的数据未通过校验：${msg}。请核对后重试。`;
    }
    if (error.code === "conflict" || error.status === 409) {
      return `操作发生状态冲突（可能运行状态已更新）：${error.message}。请刷新后重试。`;
    }
    if (error.code === "not_found" || error.status === 404) {
      return `未找到对应的场景、运行或配置记录（${error.message}），请刷新列表后重试。`;
    }
    return error.message || fallback;
  }
  if (error instanceof Error && error.message.trim()) {
    return error.message;
  }
  return fallback;
}
