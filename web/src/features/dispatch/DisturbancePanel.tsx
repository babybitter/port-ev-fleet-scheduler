import {
  Alert,
  Button,
  Card,
  Col,
  Input,
  InputNumber,
  Row,
  Segmented,
  Select,
  Space,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import { useMemo, useRef, useState } from "react";

import type { Command } from "@/shared/api/client";
import { disturbanceUnitLabel, formatUserError } from "@/shared/labels";

import {
  buildCommandPayload,
  INJECTION_PRESETS,
  resolveDefaultsForEventType,
  resolvePresetTargets,
  validateCommandBeforeSubmit,
} from "./commandHelpers";

export type DisturbanceFormKind = "disturbance" | "quality";

export interface DisturbancePreset {
  key: string;
  label: string;
  kind: DisturbanceFormKind;
  eventType: string;
  targetId: string;
  unit?: string;
  magnitude?: number;
  durationMin?: number;
  field?: string;
  value?: string;
  entityType?: "vehicle" | "charger" | "task";
}

export interface CommandSubmission {
  command_id: string;
  expected_revision: number;
  action: "disturbance.inject" | "observation.ingest";
  args: Record<string, unknown>;
}

export interface DisturbancePanelProps {
  disabled: boolean;
  currentRevision: number;
  currentSimTimeMin: number;
  scenarioId?: string | null;
  chargerIds?: readonly string[];
  vehicleIds?: readonly string[];
  taskIds?: readonly string[];
  onSubmitCommand: (submission: CommandSubmission) => Promise<Command>;
}

const DISTURBANCE_EVENT_OPTIONS = [
  { value: "charger_outage", label: "充电桩停运 (charger_outage)" },
  { value: "travel_time_surge", label: "道路通行变慢 (travel_time_surge)" },
  { value: "urgent_task_surge", label: "紧急任务集中到达 (urgent_task_surge)" },
  { value: "vehicle_delay", label: "车辆临时延误 (vehicle_delay)" },
];

export function DisturbancePanel({
  disabled,
  currentRevision,
  currentSimTimeMin,
  scenarioId,
  chargerIds,
  vehicleIds,
  taskIds,
  onSubmitCommand,
}: DisturbancePanelProps) {
  const scenarioKey = scenarioId ?? "";
  const [kind, setKind] = useState<DisturbanceFormKind>("disturbance");
  const [presetKey, setPresetKey] = useState<string>("charger_outage");
  const [eventType, setEventType] = useState("charger_outage");
  const [targetEdit, setTargetEdit] = useState<{
    scenarioKey: string;
    presetKey: string;
    text: string;
  } | null>(null);
  const [valueEdit, setValueEdit] = useState<{ scenarioKey: string; text: string } | null>(null);
  const [startMinState, setStartMinState] = useState(() => ({
    value: Math.max(0, Math.ceil(currentSimTimeMin)),
    simTimeAtEdit: currentSimTimeMin,
  }));
  const [durationMin, setDurationMin] = useState(30);
  const [magnitude, setMagnitude] = useState(1);
  const [unit, setUnit] = useState("charger_count");
  const [entityType, setEntityType] = useState<"vehicle" | "charger" | "task">("vehicle");
  const [field, setField] = useState("soc_pct");
  const [useStaleRevision, setUseStaleRevision] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [eventIdState, setEventIdState] = useState(() => ({
    auto: true,
    presetKey: "charger_outage",
    value: "DIST-CHARGER_OUTAGE-01",
  }));
  const autoEventSeqRef = useRef<Record<string, number>>({ charger_outage: 1 });

  const nextAutoEventId = (k: DisturbanceFormKind, key: string): string => {
    const seq = (autoEventSeqRef.current[key] ?? 0) + 1;
    autoEventSeqRef.current[key] = seq;
    const prefix = k === "disturbance" ? "DIST" : "OBS";
    return `${prefix}-${key.toUpperCase()}-${String(seq).padStart(2, "0")}`;
  };

  const matchedPreset = useMemo(
    () =>
      INJECTION_PRESETS.find((item) => item.kind === kind && item.eventType === eventType) ??
      INJECTION_PRESETS.find((item) => item.key === presetKey) ??
      INJECTION_PRESETS[0]!,
    [kind, eventType, presetKey],
  );

  const eventId =
    !eventIdState.auto || eventIdState.presetKey === matchedPreset.key
      ? eventIdState.value
      : `${kind === "disturbance" ? "DIST" : "OBS"}-${matchedPreset.key.toUpperCase()}-01`;

  const presets = INJECTION_PRESETS.filter((p) => p.kind === kind);

  const resolvedDefaults = useMemo(
    () =>
      resolvePresetTargets(matchedPreset, {
        scenarioId,
        chargerIds,
        vehicleIds,
        taskIds,
      }),
    [matchedPreset, scenarioId, chargerIds, vehicleIds, taskIds],
  );

  const targetId =
    targetEdit &&
    targetEdit.scenarioKey === scenarioKey &&
    targetEdit.presetKey === matchedPreset.key
      ? targetEdit.text
      : resolvedDefaults.targetId;
  const value =
    valueEdit && valueEdit.scenarioKey === scenarioKey
      ? valueEdit.text
      : (resolvedDefaults.value ?? "-25");

  // Auto-advance default startMin when the simulation clock progresses past an older default,
  // while still allowing explicit user entry of a past timestamp to be caught by validation.
  const minValidStartMin = Math.max(0, Math.ceil(currentSimTimeMin));
  const startMin =
    startMinState.value >= minValidStartMin
      ? startMinState.value
      : currentSimTimeMin > startMinState.simTimeAtEdit
        ? minValidStartMin
        : startMinState.value;

  const validation = useMemo(
    () =>
      validateCommandBeforeSubmit({
        kind,
        eventType,
        targetId,
        startMin,
        durationMin,
        magnitude,
        currentSimTimeMin,
        scenarioId,
        chargerIds,
        vehicleIds,
        taskIds,
        value,
      }),
    [
      kind,
      eventType,
      targetId,
      startMin,
      durationMin,
      magnitude,
      currentSimTimeMin,
      scenarioId,
      chargerIds,
      vehicleIds,
      taskIds,
      value,
    ],
  );

  const applyPreset = (key: string) => {
    const p = INJECTION_PRESETS.find((item) => item.key === key);
    if (!p) return;
    const resolved = resolvePresetTargets(p, { scenarioId, chargerIds, vehicleIds, taskIds });
    setPresetKey(key);
    setEventType(p.eventType);
    setTargetEdit(null);
    if (p.unit) setUnit(p.unit);
    if (p.magnitude !== undefined) setMagnitude(p.magnitude);
    if (p.durationMin !== undefined) setDurationMin(p.durationMin);
    if (p.entityType) setEntityType(p.entityType);
    if (p.field) setField(p.field);
    if (resolved.value !== undefined) setValueEdit({ scenarioKey, text: resolved.value });
    setStartMinState({ value: minValidStartMin, simTimeAtEdit: currentSimTimeMin });
    setEventIdState({
      auto: true,
      presetKey: key,
      value: nextAutoEventId(p.kind, key),
    });
  };

  const handleEventTypeSelect = (nextType: string) => {
    const nextPreset = INJECTION_PRESETS.find(
      (p) => p.kind === "disturbance" && p.eventType === nextType,
    );
    const defaults = resolveDefaultsForEventType(nextType, {
      scenarioId,
      chargerIds,
      vehicleIds,
      taskIds,
    });
    setEventType(nextType);
    if (nextPreset) {
      setPresetKey(nextPreset.key);
      if (nextPreset.durationMin !== undefined) setDurationMin(nextPreset.durationMin);
      if (nextPreset.magnitude !== undefined) setMagnitude(nextPreset.magnitude);
      if (eventIdState.auto || nextPreset.key !== matchedPreset.key) {
        setEventIdState({
          auto: true,
          presetKey: nextPreset.key,
          value: nextAutoEventId(nextPreset.kind, nextPreset.key),
        });
      }
    }
    setUnit(defaults.unit);
    setTargetEdit(null);
    setStartMinState({ value: minValidStartMin, simTimeAtEdit: currentSimTimeMin });
  };

  const handleSubmit = async () => {
    if (!validation.valid) {
      setSubmitError(validation.errors.join(" "));
      return;
    }
    setSubmitting(true);
    setSubmitError(null);
    try {
      // Preserve explicit empty global target for travel_time_surge / urgent_task_surge; never substitute C01!
      const finalTarget = targetId.trim();
      const payload = buildCommandPayload({
        kind,
        eventId: eventId || `EVT-${Date.now()}`,
        eventType,
        targetId: finalTarget,
        startMin,
        durationMin,
        magnitude,
        unit,
        entityType,
        field: field || "soc_pct",
        value,
        expectedRevision: useStaleRevision ? currentRevision + 99 : currentRevision,
      });
      const cmd = await onSubmitCommand(payload);
      if (eventIdState.auto && cmd.status === "acknowledged") {
        setEventIdState({
          auto: true,
          presetKey: matchedPreset.key,
          value: nextAutoEventId(kind, matchedPreset.key),
        });
      }
    } catch (err) {
      setSubmitError(formatUserError(err, "模拟指令提交失败，请检查运行状态后重试。"));
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Card
      size="small"
      data-testid="disturbance-panel"
      title={
        <Space wrap>
          <span>突发情况与异常数据模拟</span>
          <Tag color="blue">当前状态版本 v{currentRevision}</Tag>
          {scenarioId && <Tag>{scenarioId}</Tag>}
        </Space>
      }
      extra={
        <Segmented
          size="small"
          value={kind}
          onChange={(next) => {
            const k = next as DisturbanceFormKind;
            setKind(k);
            const first = INJECTION_PRESETS.find((p) => p.kind === k);
            if (first) applyPreset(first.key);
          }}
          options={[
            { label: "四类扰动注入", value: "disturbance" },
            { label: "四类数据质量用例", value: "quality" },
          ]}
        />
      }
    >
      <Space orientation="vertical" size={10} style={{ width: "100%" }}>
        <Space wrap size={6}>
          {presets.map((p) => (
            <Button
              key={p.key}
              size="small"
              type={matchedPreset.key === p.key ? "primary" : "default"}
              onClick={() => applyPreset(p.key)}
            >
              {p.label}
            </Button>
          ))}
        </Space>

        <Row gutter={[8, 8]}>
          <Col xs={12} md={6}>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              事件编号 (event_id)
            </Typography.Text>
            <Input
              size="small"
              aria-label="事件编号"
              value={eventId}
              onChange={(e) =>
                setEventIdState({
                  auto: false,
                  presetKey: matchedPreset.key,
                  value: e.target.value,
                })
              }
            />
          </Col>
          <Col xs={12} md={6}>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              目标对象 (target_id)
            </Typography.Text>
            <Input
              size="small"
              aria-label="目标实体"
              placeholder={
                eventType === "travel_time_surge" || eventType === "urgent_task_surge"
                  ? "可留空（全局生效）"
                  : "场景完整编号"
              }
              value={targetId}
              onChange={(e) =>
                setTargetEdit({
                  scenarioKey,
                  presetKey: matchedPreset.key,
                  text: e.target.value,
                })
              }
            />
          </Col>
          <Col xs={12} md={6}>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              生效时刻 (≥{currentSimTimeMin.toFixed(1)} 分钟)
            </Typography.Text>
            <InputNumber
              size="small"
              style={{ width: "100%" }}
              min={0}
              value={startMin}
              onChange={(v) =>
                setStartMinState({
                  value: typeof v === "number" ? v : 0,
                  simTimeAtEdit: currentSimTimeMin,
                })
              }
            />
          </Col>
          {kind === "disturbance" ? (
            <Col xs={12} md={6}>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                持续时长（分钟）/ 影响幅度（{disturbanceUnitLabel(unit)}）
              </Typography.Text>
              <Space.Compact style={{ width: "100%" }}>
                <InputNumber
                  size="small"
                  min={1}
                  value={durationMin}
                  onChange={(v) => setDurationMin(typeof v === "number" ? v : 30)}
                />
                <InputNumber
                  size="small"
                  min={0.1}
                  step={0.5}
                  value={magnitude}
                  onChange={(v) => setMagnitude(typeof v === "number" ? v : 1)}
                />
              </Space.Compact>
            </Col>
          ) : (
            <Col xs={12} md={6}>
              <Typography.Text type="secondary" style={{ fontSize: 12 }}>
                字段与观测值 ({field})
              </Typography.Text>
              <Input
                size="small"
                aria-label="观测值"
                value={value}
                onChange={(e) => setValueEdit({ scenarioKey, text: e.target.value })}
              />
            </Col>
          )}
        </Row>

        {kind === "disturbance" && (
          <Select
            aria-label="扰动类型"
            size="small"
            style={{ width: "100%", maxWidth: 280 }}
            value={eventType}
            onChange={handleEventTypeSelect}
            options={DISTURBANCE_EVENT_OPTIONS}
          />
        )}

        {validation.errors.length > 0 && (
          <Alert
            type="error"
            showIcon
            data-testid="disturbance-validation-error"
            title="输入参数校验未通过"
            description={validation.errors.join(" ")}
          />
        )}

        {validation.errors.length === 0 && validation.warnings.length > 0 && (
          <Alert
            type="info"
            showIcon
            data-testid="disturbance-future-notice"
            title="预约未来生效提示"
            description={validation.warnings.join(" ")}
          />
        )}

        {disabled && (
          <Typography.Text type="secondary" style={{ fontSize: 12 }}>
            当前运行已结束或未选中，暂不可注入新扰动或异常观测；如需演示请在运行结束前操作或新建运行。
          </Typography.Text>
        )}

        {submitError && (
          <Alert type="error" showIcon title="命令提交异常" description={submitError} />
        )}

        <Space wrap>
          <Button
            type="primary"
            size="small"
            loading={submitting}
            disabled={disabled || !validation.valid}
            data-testid="submit-command-btn"
            onClick={() => void handleSubmit()}
          >
            提交模拟指令 ({kind === "disturbance" ? "突发情况" : "异常数据"})
          </Button>
          <Tooltip title="测试用途：故意发送过期状态版本号，验证系统拦截并给出拒绝原因">
            <Button
              size="small"
              danger={useStaleRevision}
              disabled={disabled}
              data-testid="toggle-stale-rev-btn"
              onClick={() => setUseStaleRevision((prev) => !prev)}
            >
              {useStaleRevision ? "将发送过期版本号 (v+99)" : "模拟版本号冲突"}
            </Button>
          </Tooltip>
        </Space>
      </Space>
    </Card>
  );
}
