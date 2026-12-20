import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  PlayCircleOutlined,
  PushpinOutlined,
  ReloadOutlined,
  SwapOutlined,
  WarningOutlined,
} from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import {
  Alert,
  Button,
  Card,
  Checkbox,
  Col,
  Input,
  InputNumber,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import { useMemo, useState } from "react";

import {
  type ChargingPlanOutput,
  type ChargingValidateResponse,
  listChargingAlgorithms,
  listRuns,
  listScenarios,
  optimizeCharging,
  readChargingJob,
  readRun,
  readRunState,
  readScenario,
  type RunStateResponse,
  type Scenario,
  validateChargingPlan,
} from "@/shared/api/client";
import type { ChargingProblem } from "@/shared/api/generated/charging-problem.v1";
import { EChartPanel } from "@/shared/components/EChartPanel";
import {
  chargingAlgoLabel,
  CHARGING_ALGO_LABEL,
  CHARGING_CAPABILITY_LABEL,
  formatUserError,
  loadRegimeLabel,
  rejectionReasonLabel,
} from "@/shared/labels";

import type { ChargingConfigDraft } from "./configValidation";
import {
  buildProblemFromRunState,
  buildProblemFromScenario,
  createSampleChargingProblem,
  diffChargingPlans,
  formatShiftClock,
  statusLabelZh,
  statusTagColor,
  TARIFF_TEMPLATES,
  toProblemTariff,
  type SessionDiffKind,
} from "./playgroundHelpers";

export interface ChargingPlaygroundPanelProps {
  draft: ChargingConfigDraft;
  runWithSession: <T>(fn: () => Promise<T>) => Promise<T>;
}

interface AlgorithmCompareRow {
  algorithm: string;
  status: ChargingPlanOutput["status"];
  fallbackFrom: string | null;
  energyCost: number;
  peakPowerKw: number;
  totalWaitMin: number;
  servedCount: number;
  rejectedCount: number;
  wallTimeMs: number | null;
  valid: boolean;
  usable: boolean;
  detail: string;
}

function usablePlan(plan: ChargingPlanOutput | null, valid?: boolean) {
  return !!plan && !!valid && ["feasible", "optimal", "fallback"].includes(plan.status);
}
function warningText(text: string) {
  const match = text.match(/^(\w+) failed \(status=(\w+)\)$/);
  if (match)
    return (
      chargingAlgoLabel(match[1]!) + " · " + statusLabelZh(match[2] as ChargingPlanOutput["status"])
    );
  if (text.includes("validation failed"))
    return chargingAlgoLabel(text.split(" ")[0]!) + " · 方案未通过独立约束检查";
  if (text.includes(" raised ")) return chargingAlgoLabel(text.split(" ")[0]!) + " · 求解异常";
  if (text.includes("time_limit_ms") || text.includes("deadline") || text.includes("time budget"))
    return "已达到求解时限，请增加计算时间后重试。";
  return text;
}
function diagnose(problem: ChargingProblem, plan: ChargingPlanOutput) {
  const groups = new Map<string, string[]>();
  for (const rejected of plan.rejected) {
    const ids = groups.get(rejected.reason) ?? [];
    ids.push(rejected.vehicle_id);
    groups.set(rejected.reason, ids);
  }
  const advice: Record<string, string> = {
    quality_invalid: "请核对车辆电量和数据质量标记",
    horizon_exceeded: "请核对车辆空闲时间与试算区间是否相交",
    energy_infeasible: "请核对电池容量、目标电量和可用时段内能补充的电量",
    no_capacity: "请检查充电桩预约、停运时间和站点剩余功率",
    timeout: "请增加时限或减少参与车辆",
  };
  const notes: string[] = [];
  if (plan.status === "timeout") notes.push("时限内未确认可用结果，无法据此判断问题无解。");
  if (plan.status === "error") notes.push("求解或约束检查出错，请检查输入并重试。");
  if (plan.status === "infeasible") {
    if (!problem.chargers.some((c) => c.status === "available")) {
      notes.push("当前没有可用充电桩，请恢复可用桩或更换场景。");
      for (const reason of ["no_capacity", "energy_infeasible"]) {
        const ids = groups.get(reason);
        if (ids) notes.push("受影响车辆 " + ids.join("、"));
        groups.delete(reason);
      }
    } else notes.push("当前算法未能安排充电。请核对下列约束，或选用其他算法交叉验证。");
  }
  for (const [reason, ids] of groups) {
    if (reason === "energy_infeasible") {
      const unresolved: string[] = [];
      for (const id of ids) {
        const v = problem.vehicles.find((vehicle) => vehicle.vehicle_id === id);
        if (!v) {
          unresolved.push(id);
          continue;
        }
        const cap = (Math.max(0, v.target_soc_pct - v.soc_pct) * v.battery_capacity_kwh) / 100;
        const need = v.energy_need_kwh ?? cap;
        if (need > cap + 0.0001)
          notes.push(
            id +
              " 需要 " +
              need.toFixed(2) +
              " kWh，按目标电量最多可补 " +
              cap.toFixed(2) +
              " kWh。请核对补电目标。",
          );
        else unresolved.push(id);
      }
      if (unresolved.length)
        notes.push(
          unresolved.join("、") + " · 未找到满足补电量的连续时段，请核对空闲时间、预约与充电功率。",
        );
      continue;
    }
    notes.push(
      ids.join("、") + " · " + rejectionReasonLabel(reason) + "。" + (advice[reason] ?? ""),
    );
  }
  return notes.join("　");
}

type AsyncJobUiState = {
  jobId: string;
  owner: "single" | "compare";
  status: "polling" | "completed" | "failed" | "timeout" | "poll_error";
  detail?: string;
};

const VALID_CHARGING_ALGORITHMS = new Set(["auto", "heuristic", "milp_pulp", "cpsat"]);

type ManualParseResult =
  { valid: true; problem: ChargingProblem } | { valid: false; error: string };

const ALGO_OPTIONS: Array<{
  value: "auto" | "heuristic" | "milp_pulp" | "cpsat";
  label: string;
}> = [
  { value: "auto", label: CHARGING_ALGO_LABEL.auto! },
  { value: "heuristic", label: CHARGING_ALGO_LABEL.heuristic! },
  { value: "milp_pulp", label: CHARGING_ALGO_LABEL.milp_pulp! },
  { value: "cpsat", label: CHARGING_ALGO_LABEL.cpsat! },
];

const DIFF_ROW_BG: Record<SessionDiffKind, string> = {
  added: "#f6ffed",
  removed: "#fff2f0",
  changed: "#fffbe6",
  unchanged: "transparent",
};

const DIFF_TAG: Record<SessionDiffKind, { color: string; label: string }> = {
  added: { color: "green", label: "新增" },
  removed: { color: "red", label: "移除" },
  changed: { color: "orange", label: "变更" },
  unchanged: { color: "default", label: "不变" },
};

const SOURCE_LABELS: Record<"sample" | "scenario" | "run", string> = {
  sample: "内置 S003 示例（4 车 3 桩）",
  scenario: "从已有场景抽取（最多 6 辆车）",
  run: "从当前运行状态抽取（优先剩余电量 < 75% 车辆）",
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function validateChargingProblemJson(raw: string): ManualParseResult {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch (err) {
    return {
      valid: false,
      error: `JSON 语法错误：${err instanceof Error ? err.message : String(err)}`,
    };
  }
  if (!isRecord(parsed)) {
    return { valid: false, error: "根节点必须是 JSON 对象（不能为 null、数组或基础值）。" };
  }
  if (typeof parsed.request_id !== "string" || !parsed.request_id.trim()) {
    return { valid: false, error: "缺少必填字符串字段 request_id。" };
  }
  if (typeof parsed.scenario_id !== "string" || !parsed.scenario_id.trim()) {
    return { valid: false, error: "缺少必填字符串字段 scenario_id。" };
  }
  if (
    !isRecord(parsed.horizon) ||
    typeof parsed.horizon.start_min !== "number" ||
    typeof parsed.horizon.end_min !== "number" ||
    typeof parsed.horizon.slot_min !== "number"
  ) {
    return {
      valid: false,
      error: "缺少或无效的 horizon 对象（需包含数值 start_min、end_min、slot_min）。",
    };
  }
  if (!Array.isArray(parsed.vehicles)) {
    return { valid: false, error: "缺少数组字段 vehicles。" };
  }
  if (!Array.isArray(parsed.chargers)) {
    return { valid: false, error: "缺少数组字段 chargers。" };
  }
  if (
    !isRecord(parsed.station) ||
    typeof parsed.station.station_id !== "string" ||
    typeof parsed.station.max_power_kw !== "number"
  ) {
    return {
      valid: false,
      error: "缺少或无效的 station 对象（需包含 station_id 与数值 max_power_kw）。",
    };
  }
  if (!Array.isArray(parsed.tariff)) {
    return { valid: false, error: "缺少数组字段 tariff。" };
  }
  if (!isRecord(parsed.options) || typeof parsed.options.algorithm !== "string") {
    return { valid: false, error: "缺少或无效的 options 对象（需包含 algorithm 字段）。" };
  }
  if (!VALID_CHARGING_ALGORITHMS.has(parsed.options.algorithm)) {
    return {
      valid: false,
      error: `options.algorithm 必须是 auto、heuristic、milp_pulp、cpsat 之一，当前为 ${parsed.options.algorithm}。`,
    };
  }
  const timeLimit = parsed.options.time_limit_ms;
  if (
    typeof timeLimit !== "number" ||
    !Number.isInteger(timeLimit) ||
    timeLimit < 50 ||
    timeLimit > 30000
  ) {
    return {
      valid: false,
      error: "缺少或无效的 options.time_limit_ms（按契约须为 50–30000 ms 之间的整数）。",
    };
  }
  return { valid: true, problem: parsed as unknown as ChargingProblem };
}

function describeProblemOrigin(problem: ChargingProblem, meta: { sourceLabel: string }): string {
  const vehCount = Array.isArray(problem.vehicles) ? problem.vehicles.length : 0;
  const chgCount = Array.isArray(problem.chargers) ? problem.chargers.length : 0;
  const stationId = problem.station?.station_id ?? "-";
  const maxPower = problem.station?.max_power_kw ?? "-";
  const horizon = problem.horizon
    ? `${formatShiftClock(problem.horizon.start_min)}–${formatShiftClock(problem.horizon.end_min)}`
    : "-";
  const algo = chargingAlgoLabel(problem.options?.algorithm ?? "-");
  return `${meta.sourceLabel} · 请求 ${problem.request_id} · ${vehCount} 辆车 / ${chgCount} 台桩 · 站 ${stationId}（上限 ${maxPower} kW）· 时段 ${horizon} · 算法 ${algo}`;
}

export function ChargingPlaygroundPanel({ draft, runWithSession }: ChargingPlaygroundPanelProps) {
  const [algorithm, setAlgorithm] = useState<"auto" | "heuristic" | "milp_pulp" | "cpsat">("auto");
  const [timeLimitMs, setTimeLimitMs] = useState<number>(1500);
  const [asyncMode, setAsyncMode] = useState<boolean>(false);
  const seed = 2026;

  const [sourceMode, setSourceMode] = useState<"sample" | "scenario" | "run">("sample");
  const [selectedScenarioId, setSelectedScenarioId] = useState<string>("S003");
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [assembledScenario, setAssembledScenario] = useState<Scenario | null>(null);
  const [assembledRun, setAssembledRun] = useState<{
    runId: string;
    scenario: Scenario;
    state: RunStateResponse;
  } | null>(null);
  const [manualJson, setManualJson] = useState<string | null>(null);
  const [showJsonEditor, setShowJsonEditor] = useState<boolean>(false);

  const [solving, setSolving] = useState(false);
  const [comparing, setComparing] = useState(false);
  const [solveError, setSolveError] = useState<string | null>(null);
  const [compareError, setCompareError] = useState<string | null>(null);
  const [asyncJob, setAsyncJob] = useState<AsyncJobUiState | null>(null);

  const [currentPlan, setCurrentPlan] = useState<ChargingPlanOutput | null>(null);
  const [lastSolvedProblemSig, setLastSolvedProblemSig] = useState<string | null>(null);
  const [lastSolvedProblem, setLastSolvedProblem] = useState<ChargingProblem | null>(null);
  const [baselinePlan, setBaselinePlan] = useState<ChargingPlanOutput | null>(null);
  const [validation, setValidation] = useState<ChargingValidateResponse | null>(null);
  const [compareRows, setCompareRows] = useState<AlgorithmCompareRow[]>([]);
  const [compareMeta, setCompareMeta] = useState<{
    sig: string;
    summary: string;
    timeLimitMs: number;
  } | null>(null);

  const algosQuery = useQuery({
    queryKey: ["charging-algorithms"],
    queryFn: listChargingAlgorithms,
    retry: 1,
  });

  const scenariosQuery = useQuery({
    queryKey: ["playground-scenarios"],
    queryFn: () => listScenarios(),
    retry: 1,
  });

  const runsQuery = useQuery({
    queryKey: ["playground-runs"],
    queryFn: () => listRuns({ limit: 20 }),
    retry: 1,
  });

  const buildOptions = useMemo(
    () => ({
      algorithm,
      timeLimitMs,
      seed,
      slotMin: 5,
    }),
    [algorithm, timeLimitMs, seed],
  );

  const activeProblemObj = useMemo<ChargingProblem>(() => {
    const effectiveTariff = draft.tariff.length > 0 ? draft.tariff : TARIFF_TEMPLATES[0]!.periods;
    const effectiveDraft = { ...draft, tariff: effectiveTariff };

    if (sourceMode === "run" && assembledRun) {
      return buildProblemFromRunState(
        assembledRun.scenario,
        assembledRun.runId,
        assembledRun.state,
        effectiveDraft,
        buildOptions,
      );
    }
    if (sourceMode === "scenario" && assembledScenario) {
      return buildProblemFromScenario(assembledScenario, effectiveDraft, buildOptions);
    }
    return createSampleChargingProblem(effectiveDraft, buildOptions);
  }, [sourceMode, assembledRun, assembledScenario, draft, buildOptions]);

  const activeProblemJson = useMemo(
    () => (manualJson !== null ? manualJson : JSON.stringify(activeProblemObj, null, 2)),
    [manualJson, activeProblemObj],
  );

  const manualParseResult = useMemo<ManualParseResult | null>(() => {
    if (manualJson === null) {
      return null;
    }
    return validateChargingProblemJson(manualJson);
  }, [manualJson]);

  const parsedActiveProblem = useMemo<ChargingProblem | null>(() => {
    if (manualParseResult !== null) {
      return manualParseResult.valid ? manualParseResult.problem : null;
    }
    return activeProblemObj;
  }, [manualParseResult, activeProblemObj]);

  const isUsingCustomJson = manualJson !== null;
  const activeSourceSummary = useMemo(() => {
    if (isUsingCustomJson) {
      if (parsedActiveProblem) {
        const veh = Array.isArray(parsedActiveProblem.vehicles)
          ? parsedActiveProblem.vehicles.length
          : 0;
        const chg = Array.isArray(parsedActiveProblem.chargers)
          ? parsedActiveProblem.chargers.length
          : 0;
        const stationId = parsedActiveProblem.station?.station_id ?? "-";
        const maxP = parsedActiveProblem.station?.max_power_kw ?? "-";
        const horizon = parsedActiveProblem.horizon
          ? `${formatShiftClock(parsedActiveProblem.horizon.start_min)}–${formatShiftClock(parsedActiveProblem.horizon.end_min)}`
          : "-";
        const actualAlgo = chargingAlgoLabel(parsedActiveProblem.options?.algorithm ?? "-");
        const actualLimit = parsedActiveProblem.options?.time_limit_ms;
        return {
          tag: `自定义 JSON (${parsedActiveProblem.scenario_id ?? "未命名场景"})`,
          detail: `参与车辆 ${veh} 辆 · 充电桩 ${chg} 台 · 站点 ${stationId}（上限 ${maxP} kW）· 时段 ${horizon} · 实际算法 ${actualAlgo}（最长 ${actualLimit} ms）`,
        };
      }
      return {
        tag: "自定义 JSON（未通过结构校验）",
        detail: "当前手动 JSON 存在语法或必填字段错误，未自动回退为内置示例，请修正后再试算。",
      };
    }
    if (sourceMode === "run") {
      if (assembledRun) {
        return {
          tag: `运行 ${assembledRun.runId} (${assembledRun.scenario.scenario_id} · ${assembledRun.state.sim_time_min.toFixed(1)} 分钟)`,
          detail: `参与车辆 ${activeProblemObj.vehicles.length} 辆 · 充电桩 ${activeProblemObj.chargers.length} 台 · 站点 ${activeProblemObj.station.station_id}（上限 ${activeProblemObj.station.max_power_kw} kW）· 时段 ${formatShiftClock(activeProblemObj.horizon.start_min)}–${formatShiftClock(activeProblemObj.horizon.end_min)} · 算法 ${chargingAlgoLabel(algorithm)}（最长 ${timeLimitMs} ms）`,
        };
      }
      return {
        tag: `${SOURCE_LABELS.run}（尚未加载，暂用内置 S003 示例）`,
        detail: `请先选择运行并点击「加载运行状态」 · 当前预览 ${activeProblemObj.vehicles.length} 辆车 · 算法 ${chargingAlgoLabel(algorithm)}`,
      };
    }
    if (sourceMode === "scenario") {
      if (assembledScenario) {
        return {
          tag: `场景 ${assembledScenario.scenario_id}`,
          detail: `参与车辆 ${activeProblemObj.vehicles.length} 辆 · 充电桩 ${activeProblemObj.chargers.length} 台 · 站点 ${activeProblemObj.station.station_id}（上限 ${activeProblemObj.station.max_power_kw} kW）· 时段 ${formatShiftClock(activeProblemObj.horizon.start_min)}–${formatShiftClock(activeProblemObj.horizon.end_min)} · 算法 ${chargingAlgoLabel(algorithm)}（最长 ${timeLimitMs} ms）`,
        };
      }
      return {
        tag: `${SOURCE_LABELS.scenario}（尚未加载，暂用内置 S003 示例）`,
        detail: `请先选择场景并点击「加载场景数据」 · 当前预览 ${activeProblemObj.vehicles.length} 辆车 · 算法 ${chargingAlgoLabel(algorithm)}`,
      };
    }
    return {
      tag: SOURCE_LABELS.sample,
      detail: `参与车辆 ${activeProblemObj.vehicles.length} 辆 · 充电桩 ${activeProblemObj.chargers.length} 台 · 站点 ${activeProblemObj.station.station_id}（上限 ${activeProblemObj.station.max_power_kw} kW）· 时段 ${formatShiftClock(activeProblemObj.horizon.start_min)}–${formatShiftClock(activeProblemObj.horizon.end_min)} · 算法 ${chargingAlgoLabel(algorithm)}（最长 ${timeLimitMs} ms）`,
    };
  }, [
    isUsingCustomJson,
    parsedActiveProblem,
    sourceMode,
    assembledRun,
    assembledScenario,
    activeProblemObj,
    algorithm,
    timeLimitMs,
  ]);

  const isResultStale =
    currentPlan !== null &&
    lastSolvedProblemSig !== null &&
    (manualParseResult?.valid === false || lastSolvedProblemSig !== activeProblemJson);

  const isCompareStale =
    compareRows.length > 0 &&
    compareMeta !== null &&
    (manualParseResult?.valid === false ||
      compareMeta.sig !== activeProblemJson ||
      (manualJson === null && compareMeta.timeLimitMs !== timeLimitMs));

  const parseActiveProblem = (): ChargingProblem | null => {
    if (manualJson !== null) {
      const res = validateChargingProblemJson(manualJson);
      if (!res.valid) {
        setSolveError(res.error);
        return null;
      }
      setSolveError(null);
      return res.problem;
    }
    setSolveError(null);
    return activeProblemObj;
  };

  const handleLoadFromScenario = async () => {
    setSolveError(null);
    try {
      const scenario = await readScenario(selectedScenarioId);
      setAssembledScenario(scenario);
      setManualJson(null);
      setSourceMode("scenario");
    } catch (err) {
      if (currentPlan && usablePlan(currentPlan, validation?.valid)) setBaselinePlan(currentPlan);
      setCurrentPlan(null);
      setSolveError(formatUserError(err, "加载数据失败，请稍后重试。"));
    }
  };

  const handleLoadFromRun = async () => {
    const targetRunId = selectedRunId || runsQuery.data?.[0]?.run_id;
    if (!targetRunId) {
      setSolveError("当前没有可用的历史或实时运行，请先在调度台创建运行或使用场景加载。");
      return;
    }
    setSolveError(null);
    try {
      const run = await readRun(targetRunId);
      const [scenario, state] = await Promise.all([
        readScenario(run.scenario_id),
        readRunState(targetRunId),
      ]);
      setAssembledRun({ runId: targetRunId, scenario, state });
      setManualJson(null);
      setSelectedRunId(targetRunId);
      setSourceMode("run");
    } catch (err) {
      setSolveError(formatUserError(err, "加载运行状态失败，请稍后重试。"));
    }
  };

  const pollAsyncJob = async (
    jobId: string,
    owner: "single" | "compare",
    throwOnFailure = true,
  ): Promise<ChargingPlanOutput | null> => {
    for (let attempt = 0; attempt < 30; attempt++) {
      let job;
      try {
        job = await readChargingJob(jobId);
      } catch (err) {
        const reason = err instanceof Error ? err.message : String(err);
        const detail = `状态查询请求中断（${reason}），无法确认后台作业最终结果，请稍后核查后台作业状态。`;
        if (owner === "single") {
          setAsyncJob({ jobId, owner: "single", status: "poll_error", detail });
          throw new Error(`轮询状态查询中断，后台作业 ${jobId} 结果未知。`, { cause: err });
        }
        throw new Error(`横向对比轮询作业 ${jobId} 状态查询中断（后台结果未知）：${reason}`, {
          cause: err,
        });
      }
      if (job.status === "completed" && job.plan) {
        if (owner === "single") {
          setAsyncJob({ jobId, owner: "single", status: "completed" });
        }
        return job.plan;
      }
      if (job.status === "failed") {
        const msg = job.error?.message ?? "后台充电优化计算失败";
        if (owner === "single") {
          setAsyncJob({ jobId, owner: "single", status: "failed", detail: msg });
          if (throwOnFailure) {
            throw new Error("后台充电优化任务执行失败，详见上方任务状态。");
          }
          return null;
        }
        throw new Error(`横向对比后台任务 ${jobId} 执行失败：${msg}`);
      }
      await new Promise((resolve) => setTimeout(resolve, 200));
    }
    const msg = `查询超过最大等待时长（6 秒），后台计算结果尚未返回，请稍后重试或核查任务状态。`;
    if (owner === "single") {
      setAsyncJob({ jobId, owner: "single", status: "timeout", detail: msg });
    }
    throw new Error(`后台充电优化任务 ${jobId} 查询超时（后台结果未知）。`);
  };

  const handleSolve = async () => {
    const problem = parseActiveProblem();
    if (!problem) return;

    const solvedSig = activeProblemJson;
    setSolving(true);
    setSolveError(null);
    setAsyncJob(null);
    try {
      const res = await runWithSession(() =>
        optimizeCharging(problem, { asyncMode, fallback: true }),
      );
      let plan: ChargingPlanOutput;
      if (res.kind === "accepted") {
        setAsyncJob({ jobId: res.accepted.job_id, owner: "single", status: "polling" });
        plan = (await pollAsyncJob(res.accepted.job_id, "single"))!;
      } else {
        plan = res.plan;
      }

      const check = await runWithSession(() => validateChargingPlan(problem, plan));
      if (currentPlan && usablePlan(currentPlan, validation?.valid)) {
        setBaselinePlan(currentPlan);
      }
      setCurrentPlan(plan);
      setValidation(check);
      setLastSolvedProblemSig(solvedSig);
      setLastSolvedProblem(problem);
    } catch (err) {
      setSolveError(formatUserError(err, "充电方案计算失败，请检查输入参数后重试。"));
    } finally {
      setSolving(false);
    }
  };

  const handleCompareAlgorithms = async () => {
    const base = parseActiveProblem();
    if (!base) return;

    const compareSig = activeProblemJson;
    const effectiveCompareTimeLimitMs =
      manualJson !== null ? base.options.time_limit_ms : timeLimitMs;
    const originDesc = describeProblemOrigin(base, { sourceLabel: activeSourceSummary.tag });
    setComparing(true);
    setCompareError(null);
    const candidates: Array<"heuristic" | "milp_pulp" | "cpsat"> = [
      "heuristic",
      "milp_pulp",
      "cpsat",
    ];
    const rows: AlgorithmCompareRow[] = [];
    try {
      for (const algo of candidates) {
        const prob: ChargingProblem = {
          ...base,
          request_id: `${base.request_id}-${algo}`,
          options: { ...base.options, algorithm: algo, time_limit_ms: effectiveCompareTimeLimitMs },
        };
        try {
          const res = await runWithSession(() => optimizeCharging(prob));
          let plan: ChargingPlanOutput;
          if (res.kind === "accepted") {
            plan = (await pollAsyncJob(res.accepted.job_id, "compare"))!;
          } else {
            plan = res.plan;
          }
          const check = await runWithSession(() => validateChargingPlan(prob, plan));
          rows.push({
            algorithm: algo,
            status: plan.status,
            fallbackFrom: plan.algorithm.fallback_from ?? null,
            energyCost: plan.metrics.energy_cost,
            peakPowerKw: plan.metrics.peak_power_kw,
            totalWaitMin: plan.metrics.total_wait_min,
            servedCount: plan.sessions.length,
            rejectedCount: plan.rejected.length,
            wallTimeMs: plan.solver?.wall_time_ms ?? null,
            valid: check.valid,
            usable: usablePlan(plan, check.valid),
            detail: !check.valid
              ? "独立约束检查失败。" + check.violations.join("、")
              : diagnose(prob, plan),
          });
        } catch (error) {
          const message = formatUserError(error, "本次计算失败，请检查参数或重新试算。");
          rows.push({
            algorithm: algo,
            status: "error",
            fallbackFrom: null,
            energyCost: 0,
            peakPowerKw: 0,
            totalWaitMin: 0,
            servedCount: 0,
            rejectedCount: 0,
            wallTimeMs: null,
            valid: false,
            usable: false,
            detail: message,
          });
          setCompareError(message);
        }
      }
      setCompareRows(rows);
      setCompareMeta({
        sig: compareSig,
        summary: originDesc,
        timeLimitMs: effectiveCompareTimeLimitMs,
      });
    } catch (err) {
      setCompareError(formatUserError(err, "多算法对比计算失败，请稍后重试。"));
    } finally {
      setComparing(false);
    }
  };

  const usable = usablePlan(currentPlan, validation?.valid);
  const diagnosis =
    lastSolvedProblem && currentPlan ? diagnose(lastSolvedProblem, currentPlan) : "";
  const diffSummary = useMemo(
    () => (currentPlan ? diffChargingPlans(usable ? baselinePlan : null, currentPlan) : null),
    [baselinePlan, currentPlan, usable],
  );

  const powerChartOption = useMemo(() => {
    if (!currentPlan || currentPlan.station_load.length === 0) return null;
    const loads = currentPlan.station_load;
    const xLabels = loads.map((l) => formatShiftClock(l.start_min));
    const powerValues = loads.map((l) => Number(l.power_kw.toFixed(2)));
    const usedTariff = lastSolvedProblem?.tariff ?? toProblemTariff(draft.tariff);
    const stationLimitKw =
      lastSolvedProblem?.station.max_power_kw ?? activeProblemObj.station.max_power_kw;
    const priceValues = loads.map((l) => {
      const matched = usedTariff.find((p) => l.start_min >= p.start_min && l.start_min < p.end_min);
      return matched ? matched.price_per_kwh : 0.75;
    });

    return {
      tooltip: { trigger: "axis" as const },
      legend: { top: 4 },
      grid: { left: 48, right: 48, top: 34, bottom: 28 },
      xAxis: { type: "category" as const, data: xLabels, name: "时刻" },
      yAxis: [
        { type: "value" as const, name: "功率 (kW)", min: 0 },
        { type: "value" as const, name: "元/kWh", min: 0 },
      ],
      series: [
        {
          name: "站点总充电功率",
          type: "bar" as const,
          data: powerValues,
          itemStyle: { color: "#087F78" },
          markLine: {
            silent: true,
            symbol: "none",
            lineStyle: { type: "dashed" as const, color: "#cf1322" },
            data: [{ yAxis: stationLimitKw, name: `站点功率上限 (${stationLimitKw} kW)` }],
          },
        },
        {
          name: "分时电费单价",
          type: "line" as const,
          yAxisIndex: 1,
          step: "end" as const,
          symbol: "none",
          lineStyle: { color: "#fa8c16", width: 2 },
          data: priceValues,
        },
      ],
    };
  }, [currentPlan, lastSolvedProblem, draft.tariff, activeProblemObj.station.max_power_kw]);

  const jsonErrorMessage =
    manualParseResult && !manualParseResult.valid ? manualParseResult.error : null;
  const canSubmitActive = manualParseResult === null || manualParseResult.valid;

  return (
    <Card
      size="small"
      data-testid="charging-playground-card"
      title="在线充电试算与方案差异对比"
      extra={
        algosQuery.data?.fallback_chain ? (
          <Space wrap size={4}>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              自动接力顺序：
            </Typography.Text>
            {algosQuery.data.fallback_chain.map((name) => (
              <Tag key={name} color="geekblue">
                {chargingAlgoLabel(name)}
              </Tag>
            ))}
          </Space>
        ) : undefined
      }
    >
      <Space orientation="vertical" size={14} style={{ width: "100%" }}>
        {algosQuery.isError && (
          <Alert
            type="error"
            showIcon
            title="充电求解器列表加载失败"
            description={formatUserError(algosQuery.error, "请稍后重试。")}
            action={
              <Button size="small" onClick={() => void algosQuery.refetch()}>
                重试
              </Button>
            }
          />
        )}
        {scenariosQuery.isError && (
          <Alert
            type="error"
            showIcon
            title="试算场景列表加载失败"
            description={formatUserError(scenariosQuery.error, "请稍后重试。")}
            action={
              <Button size="small" onClick={() => void scenariosQuery.refetch()}>
                重试
              </Button>
            }
          />
        )}
        {runsQuery.isError && (
          <Alert
            type="error"
            showIcon
            title="试算运行列表加载失败"
            description={formatUserError(runsQuery.error, "请稍后重试。")}
            action={
              <Button size="small" onClick={() => void runsQuery.refetch()}>
                重试
              </Button>
            }
          />
        )}

        {algosQuery.data?.algorithms && (
          <Space wrap size={6} data-testid="registered-algorithms-bar">
            <Typography.Text strong style={{ fontSize: 12 }}>
              可用充电优化算法：
            </Typography.Text>
            {algosQuery.data.algorithms.map((a) => (
              <Tag
                key={a.name}
                color="cyan"
                style={{ whiteSpace: "normal", maxWidth: "100%", height: "auto" }}
              >
                {a.name} v{a.version}（
                {a.capabilities.map((cap) => CHARGING_CAPABILITY_LABEL[cap] ?? cap).join("、")}）
              </Tag>
            ))}
          </Space>
        )}

        {/* Problem assembly & solver controls */}
        <Space wrap size={10} align="center">
          <Select
            size="small"
            aria-label="试算装配来源"
            data-testid="playground-source-select"
            style={{ width: 185 }}
            value={sourceMode}
            options={[
              { value: "sample", label: "内置 S003 示例" },
              { value: "scenario", label: "从场景加载" },
              { value: "run", label: "从运行状态加载" },
            ]}
            onChange={(val: "sample" | "scenario" | "run") => {
              setSourceMode(val);
              setManualJson(null);
            }}
          />
          {sourceMode === "scenario" && (
            <>
              <Select
                size="small"
                showSearch
                aria-label="选择试算场景"
                data-testid="playground-scenario-select"
                style={{ width: 195 }}
                value={selectedScenarioId}
                options={(scenariosQuery.data ?? []).map((s) => ({
                  value: s.scenario_id,
                  label: `${s.scenario_id}（${loadRegimeLabel(s.load_regime)}）`,
                }))}
                onChange={setSelectedScenarioId}
              />
              <Button
                size="small"
                icon={<ReloadOutlined />}
                data-testid="load-scenario-problem-btn"
                onClick={() => void handleLoadFromScenario()}
              >
                加载场景数据
              </Button>
            </>
          )}
          {sourceMode === "run" && (
            <>
              <Select
                size="small"
                showSearch
                aria-label="选择试算运行"
                data-testid="playground-run-select"
                style={{ flex: "1 1 180px", maxWidth: 220, minWidth: 0 }}
                placeholder="选择已有运行"
                value={selectedRunId || undefined}
                options={(runsQuery.data ?? []).map((r) => ({
                  value: r.run_id,
                  label: `${r.run_id} (${r.scenario_id} · ${r.sim_time_min} 分钟)`,
                }))}
                onChange={setSelectedRunId}
              />
              <Button
                size="small"
                icon={<ReloadOutlined />}
                data-testid="load-run-problem-btn"
                onClick={() => void handleLoadFromRun()}
              >
                加载运行状态
              </Button>
            </>
          )}

          <Select
            size="small"
            aria-label="试算算法"
            data-testid="playground-algo-select"
            style={{ width: 225 }}
            value={algorithm}
            options={ALGO_OPTIONS}
            onChange={(val: "auto" | "heuristic" | "milp_pulp" | "cpsat") => {
              setAlgorithm(val);
            }}
          />
          <Tooltip title="系统最多用来计算充电方案的时间（范围 50–30000 毫秒）；时间越长越有机会找到更省电费的方案">
            <InputNumber
              size="small"
              aria-label="时限毫秒"
              style={{ width: 105 }}
              min={50}
              max={30000}
              step={100}
              value={timeLimitMs}
              addonAfter="ms"
              onChange={(val) => {
                setTimeLimitMs(typeof val === "number" ? val : 1500);
              }}
            />
          </Tooltip>
          <Tooltip title="勾选后提交至后台排队计算，适合较长时限或大规模车队">
            <Checkbox
              checked={asyncMode}
              data-testid="async-mode-checkbox"
              onChange={(e) => setAsyncMode(e.target.checked)}
            >
              后台异步计算
            </Checkbox>
          </Tooltip>
          <Button
            size="small"
            type="primary"
            icon={<PlayCircleOutlined />}
            loading={solving}
            disabled={!canSubmitActive}
            data-testid="run-optimize-btn"
            onClick={() => void handleSolve()}
          >
            生成充电方案
          </Button>
          <Button
            size="small"
            icon={<SwapOutlined />}
            loading={comparing}
            disabled={!canSubmitActive}
            data-testid="compare-algos-btn"
            onClick={() => void handleCompareAlgorithms()}
          >
            多算法横向对比
          </Button>
          <Button
            size="small"
            onClick={() => setShowJsonEditor((prev) => !prev)}
            data-testid="toggle-json-editor-btn"
          >
            {showJsonEditor ? "收起 Problem JSON" : "编辑 Problem JSON"}
          </Button>
          {isUsingCustomJson && (
            <Button
              size="small"
              onClick={() => {
                setManualJson(null);
                setSolveError(null);
              }}
            >
              恢复自动加载
            </Button>
          )}
        </Space>

        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          单次试算失败时自动尝试备用算法，显示实际采用的方案。横向对比各自独立求解，未取得有效方案的指标显示为「—」。
        </Typography.Text>
        <div
          data-testid="playground-input-summary"
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: 8,
            alignItems: "center",
            padding: "8px 12px",
            borderRadius: 6,
            background: "#F8FAFC",
            border: "1px solid #E2E8F0",
            fontSize: 12,
          }}
        >
          <Tag
            color={
              manualParseResult && !manualParseResult.valid
                ? "error"
                : isUsingCustomJson
                  ? "purple"
                  : "blue"
            }
            style={{ marginInlineEnd: 0 }}
          >
            当前输入：{activeSourceSummary.tag}
          </Tag>
          <Typography.Text type="secondary">{activeSourceSummary.detail}</Typography.Text>
          {baselinePlan && (
            <Tag color="geekblue" style={{ marginInlineEnd: 0 }}>
              对比基准：{baselinePlan.request_id} ({baselinePlan.algorithm.name})
            </Tag>
          )}
        </div>

        {showJsonEditor && (
          <Input.TextArea
            rows={6}
            aria-label="ChargingProblem JSON"
            data-testid="problem-json-textarea"
            value={activeProblemJson}
            onChange={(e) => setManualJson(e.target.value)}
          />
        )}

        {jsonErrorMessage && (
          <Alert
            type="error"
            showIcon
            data-testid="problem-json-error"
            title="ChargingProblem JSON 解析失败"
            description={jsonErrorMessage}
          />
        )}
        {solveError && (
          <Alert
            type="error"
            showIcon
            data-testid="playground-solve-error"
            title="在线试算失败"
            description={solveError}
          />
        )}
        {compareError && (
          <Alert
            type="error"
            showIcon
            data-testid="playground-compare-error"
            title="多算法横向对比失败"
            description={compareError}
          />
        )}
        {asyncJob && (
          <Alert
            type={
              asyncJob.status === "completed" || asyncJob.status === "polling"
                ? "info"
                : asyncJob.status === "poll_error" || asyncJob.status === "timeout"
                  ? "warning"
                  : "error"
            }
            showIcon
            data-testid="async-job-banner"
            title={
              asyncJob.status === "polling"
                ? `后台充电计算任务已受理（任务号：${asyncJob.jobId}），正在轮询等待计算完成…`
                : asyncJob.status === "completed"
                  ? `后台充电计算任务已完成（任务号：${asyncJob.jobId}）`
                  : asyncJob.status === "poll_error"
                    ? `后台充电计算任务状态查询中断（任务号：${asyncJob.jobId}），后台结果未知`
                    : asyncJob.status === "timeout"
                      ? `后台充电计算任务查询超时（任务号：${asyncJob.jobId}），后台结果未知`
                      : `后台充电计算任务执行失败（任务号：${asyncJob.jobId}）`
            }
            description={asyncJob.detail}
          />
        )}
        {isResultStale && (
          <Alert
            type="warning"
            showIcon
            data-testid="playground-stale-banner"
            title="当前输入参数或电价/权重草稿已修改，下方方案基于上一次计算请求，请重新点击「生成充电方案」。"
          />
        )}

        {currentPlan && validation && diffSummary && (
          <>
            {/* Status, fallback_from, and independent hard-constraint validation banner */}
            <Alert
              type={
                currentPlan.status === "fallback" || !usable || !validation.valid
                  ? "warning"
                  : "success"
              }
              showIcon
              data-testid="optimize-status-banner"
              title={
                <Space wrap size={8}>
                  <Tag color={statusTagColor(currentPlan.status)} data-testid="plan-status-tag">
                    {statusLabelZh(currentPlan.status)}
                  </Tag>
                  <Typography.Text strong>
                    算法：{chargingAlgoLabel(currentPlan.algorithm.name)} v
                    {currentPlan.algorithm.version}
                  </Typography.Text>
                  <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                    请求算法：{chargingAlgoLabel(lastSolvedProblem?.options.algorithm ?? "auto")} ·
                    请求号：{currentPlan.request_id}
                  </Typography.Text>
                  {currentPlan.status === "fallback" && currentPlan.algorithm.fallback_from && (
                    <Tag color="orange" data-testid="plan-fallback-tag">
                      回退自：{currentPlan.algorithm.fallback_from}
                    </Tag>
                  )}
                  {currentPlan.solver?.wall_time_ms !== null &&
                    currentPlan.solver?.wall_time_ms !== undefined && (
                      <Typography.Text type="secondary">
                        计算用时 {currentPlan.solver.wall_time_ms.toFixed(1)} ms
                      </Typography.Text>
                    )}
                  <Tag
                    color={usable ? "success" : "error"}
                    icon={usable ? <CheckCircleOutlined /> : <CloseCircleOutlined />}
                    data-testid="plan-validate-tag"
                  >
                    {!usable && validation.valid
                      ? "无有效方案可供执行"
                      : validation.valid
                        ? "安全与功率约束检查通过（0 余量违规）"
                        : `独立校验失败 (${validation.violations.length} 项违规)`}
                  </Tag>
                  <Button
                    size="small"
                    icon={<PushpinOutlined />}
                    disabled={!usable}
                    data-testid="pin-baseline-btn"
                    onClick={() => setBaselinePlan(currentPlan)}
                  >
                    设为对比基准
                  </Button>
                </Space>
              }
              description={
                diagnosis ||
                (currentPlan.warnings && currentPlan.warnings.length > 0) ||
                validation.violations.length > 0 ? (
                  <Space orientation="vertical" size={2}>
                    {diagnosis && <Typography.Text type="warning">{diagnosis}</Typography.Text>}
                    {currentPlan.warnings?.map((w) => (
                      <Typography.Text key={w} type="warning">
                        <WarningOutlined /> {warningText(w)}
                      </Typography.Text>
                    ))}
                    {validation.violations.map((v) => (
                      <Typography.Text key={v} type="danger">
                        • {v}
                      </Typography.Text>
                    ))}
                  </Space>
                ) : undefined
              }
            />

            {/* Metric diffs */}
            <Row gutter={[10, 10]} data-testid="plan-diff-section">
              {diffSummary.metrics.map((m) => {
                const tagColor =
                  m.trend === "improved" ? "green" : m.trend === "worsened" ? "red" : "default";
                const prefix = m.delta > 0 ? "+" : "";
                return (
                  <Col xs={12} md={6} key={m.key}>
                    <div
                      style={{
                        border: "1px solid #e2e8f0",
                        borderRadius: 6,
                        padding: "8px 10px",
                      }}
                    >
                      <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                        {m.label}
                      </Typography.Text>
                      <div style={{ fontSize: 18, fontWeight: 600, marginTop: 2 }}>
                        {usable ? m.after.toFixed(1) + " " + m.unit : "—"}
                      </div>
                      <Space size={6} style={{ marginTop: 2 }}>
                        {!usable ? (
                          "暂无有效指标"
                        ) : diffSummary.hasBaseline ? (
                          <>
                            <Tag color={tagColor} style={{ marginInlineEnd: 0 }}>
                              {prefix}
                              {m.delta.toFixed(1)} {m.unit}
                            </Tag>
                            <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                              对比基线 {m.before.toFixed(1)}
                            </Typography.Text>
                          </>
                        ) : (
                          <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                            首次试算（再次试算自动高亮差异）
                          </Typography.Text>
                        )}
                      </Space>
                    </div>
                  </Col>
                );
              })}
            </Row>

            <Row gutter={[14, 14]}>
              {/* Power curve chart */}
              <Col xs={24} lg={11}>
                <Typography.Text strong>
                  各时段站点总充电功率与分时电价（{currentPlan.sessions.length} 辆车已排充 ·{" "}
                  {currentPlan.rejected.length} 辆未排入）
                </Typography.Text>
                {usable && powerChartOption ? (
                  <div aria-label="各时段站点总充电功率与电价图">
                    <EChartPanel option={powerChartOption} height={260} testId="plan-power-chart" />
                  </div>
                ) : (
                  <Alert
                    type="info"
                    showIcon
                    style={{ marginTop: 8 }}
                    title="当前方案无站级功率输出（可能计算超时或暂无可行充电时段）。"
                  />
                )}
              </Col>

              {/* Session diff table */}
              <Col xs={24} lg={13}>
                <Space style={{ justifyContent: "space-between", width: "100%", marginBottom: 6 }}>
                  <Typography.Text strong>
                    车辆充电排班明细与差异对比 ({diffSummary.sessions.length} 辆)
                  </Typography.Text>
                  {diffSummary.hasBaseline && (
                    <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                      绿=新增 · 橙=变更 · 红=移除
                    </Typography.Text>
                  )}
                </Space>
                <Table
                  rowKey="vehicleId"
                  size="small"
                  pagination={false}
                  scroll={{ x: "max-content" }}
                  data-testid="plan-sessions-diff-table"
                  dataSource={usable ? diffSummary.sessions : []}
                  onRow={(record) => ({
                    style: { background: DIFF_ROW_BG[record.kind] },
                  })}
                  columns={[
                    {
                      title: "车辆",
                      dataIndex: "vehicleId",
                      width: 96,
                      render: (vid: string, r) => (
                        <Space size={4}>
                          <Typography.Text strong delete={r.kind === "removed"}>
                            {vid}
                          </Typography.Text>
                          {diffSummary.hasBaseline && (
                            <Tag color={DIFF_TAG[r.kind].color} style={{ marginInlineEnd: 0 }}>
                              {DIFF_TAG[r.kind].label}
                            </Tag>
                          )}
                        </Space>
                      ),
                    },
                    {
                      title: "充电桩",
                      width: 92,
                      render: (_v, r) => r.after?.charger_id ?? r.before?.charger_id ?? "-",
                    },
                    {
                      title: "充电时段",
                      width: 112,
                      render: (_v, r) => {
                        const s = r.after ?? r.before;
                        return s
                          ? `${formatShiftClock(s.start_min)}–${formatShiftClock(s.end_min)}`
                          : "-";
                      },
                    },
                    {
                      title: "剩余电量 / 补电量",
                      render: (_v, r) => {
                        const s = r.after ?? r.before;
                        if (!s) return "-";
                        return `${s.soc_before_pct.toFixed(0)}% → ${s.soc_after_pct.toFixed(0)}% (${s.energy_kwh.toFixed(1)} kWh)`;
                      },
                    },
                    {
                      title: "差异说明",
                      render: (_v, r) =>
                        r.changes.length > 0 ? r.changes.join("；") : "与基准一致",
                    },
                  ]}
                />
                {currentPlan.rejected.length > 0 && (
                  <div style={{ marginTop: 8 }}>
                    <Typography.Text type="danger" strong style={{ fontSize: 12 }}>
                      未排入充电的车辆：
                    </Typography.Text>
                    {currentPlan.rejected.map((rej) => (
                      <Tag key={rej.vehicle_id} color="red" style={{ marginLeft: 4 }}>
                        {rej.vehicle_id}（
                        {rej.reason === "energy_infeasible"
                          ? "补电需求未满足"
                          : rejectionReasonLabel(rej.reason)}
                        ）
                      </Tag>
                    ))}
                  </div>
                )}
              </Col>
            </Row>
          </>
        )}

        {compareRows.length > 0 && (
          <div data-testid="algo-compare-section">
            <Space wrap style={{ marginBottom: 6 }}>
              <Typography.Text strong>
                多算法横向对比（同问题 · 时限 {compareMeta?.timeLimitMs ?? timeLimitMs} ms）
              </Typography.Text>
              {compareMeta && <Tag color="blue">来源：{compareMeta.summary}</Tag>}
              {isCompareStale && (
                <Tag color="warning" data-testid="algo-compare-stale-tag">
                  当前输入已变更，下方对比表为上一次请求结果
                </Tag>
              )}
            </Space>
            {compareRows
              .filter((row) => row.detail)
              .map((row) => (
                <Alert
                  key={row.algorithm}
                  type="warning"
                  showIcon
                  style={{ marginTop: 6 }}
                  title={chargingAlgoLabel(row.algorithm)}
                  description={row.detail}
                />
              ))}
            <Table<AlgorithmCompareRow>
              rowKey="algorithm"
              size="small"
              pagination={false}
              scroll={{ x: "max-content" }}
              style={{ marginTop: 6 }}
              dataSource={compareRows}
              columns={[
                {
                  title: "算法",
                  dataIndex: "algorithm",
                  width: 150,
                  render: (algo: string) => chargingAlgoLabel(algo),
                },
                {
                  title: "状态",
                  width: 165,
                  render: (_v, r) => (
                    <Space size={4}>
                      <Tag color={statusTagColor(r.status)}>{statusLabelZh(r.status)}</Tag>
                      {r.fallbackFrom && <Tag color="orange">← {r.fallbackFrom}</Tag>}
                    </Space>
                  ),
                },
                {
                  title: "电费 (元)",
                  dataIndex: "energyCost",
                  width: 90,
                  render: (v: number, r) => (r.usable ? v.toFixed(1) : "—"),
                },
                {
                  title: "最高功率 (kW)",
                  dataIndex: "peakPowerKw",
                  width: 105,
                  render: (v: number, r) => (r.usable ? v.toFixed(0) : "—"),
                },
                {
                  title: "总排队 (分钟)",
                  dataIndex: "totalWaitMin",
                  width: 105,
                  render: (v: number, r) => (r.usable ? v.toFixed(1) : "—"),
                },
                {
                  title: "已排充 / 未排入",
                  width: 112,
                  render: (_v, r) =>
                    r.status === "error" ? "—" : `${r.servedCount} / ${r.rejectedCount}`,
                },
                {
                  title: "计算用时 (ms)",
                  dataIndex: "wallTimeMs",
                  width: 105,
                  render: (v: number | null) => (v !== null ? v.toFixed(1) : "-"),
                },
                {
                  title: "约束检查",
                  dataIndex: "valid",
                  width: 96,
                  render: (ok: boolean, r) =>
                    !r.usable && (ok || r.status === "error") ? (
                      "—"
                    ) : (
                      <Tag color={ok ? "green" : "red"}>{ok ? "通过" : "违规"}</Tag>
                    ),
                },
              ]}
            />
          </div>
        )}
      </Space>
    </Card>
  );
}
