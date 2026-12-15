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
  Typography,
} from "antd";
import { useState } from "react";

import type { Command } from "@/shared/api/client";

import { buildCommandPayload, DISTURBANCE_UNITS, INJECTION_PRESETS } from "./commandHelpers";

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
  onSubmitCommand: (submission: CommandSubmission) => Promise<Command>;
}

export function DisturbancePanel({
  disabled,
  currentRevision,
  currentSimTimeMin,
  onSubmitCommand,
}: DisturbancePanelProps) {
  const [kind, setKind] = useState<DisturbanceFormKind>("disturbance");
  const [presetKey, setPresetKey] = useState<string>("charger_outage");
  const [eventId, setEventId] = useState("DIST-UI-01");
  const [eventType, setEventType] = useState("charger_outage");
  const [targetId, setTargetId] = useState("C01");
  const [startMin, setStartMin] = useState(60);
  const [durationMin, setDurationMin] = useState(30);
  const [magnitude, setMagnitude] = useState(1);
  const [unit, setUnit] = useState("charger_count");
  const [entityType, setEntityType] = useState<"vehicle" | "charger" | "task">("vehicle");
  const [field, setField] = useState("soc_pct");
  const [value, setValue] = useState("-25");
  const [useStaleRevision, setUseStaleRevision] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState<string | null>(null);

  const presets = INJECTION_PRESETS.filter((p) => p.kind === kind);

  const applyPreset = (key: string) => {
    const p = INJECTION_PRESETS.find((item) => item.key === key);
    if (!p) return;
    setPresetKey(key);
    setEventType(p.eventType);
    setTargetId(p.targetId);
    if (p.unit) setUnit(p.unit);
    if (p.magnitude !== undefined) setMagnitude(p.magnitude);
    if (p.durationMin !== undefined) setDurationMin(p.durationMin);
    if (p.entityType) setEntityType(p.entityType);
    if (p.field) setField(p.field);
    if (p.value !== undefined) setValue(p.value);
    setStartMin(Math.max(0, Math.round(currentSimTimeMin)));
    setEventId(
      `${p.kind === "disturbance" ? "DIST" : "OBS"}-${key.toUpperCase()}-${Date.now() % 10000}`,
    );
  };

  const handleSubmit = async () => {
    setSubmitting(true);
    setSubmitError(null);
    try {
      const payload = buildCommandPayload({
        kind,
        eventId: eventId || `EVT-${Date.now()}`,
        eventType,
        targetId: targetId || "C01",
        startMin,
        durationMin,
        magnitude,
        unit,
        entityType,
        field: field || "soc_pct",
        value,
        expectedRevision: useStaleRevision ? currentRevision + 99 : currentRevision,
      });
      await onSubmitCommand(payload);
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : String(err));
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
          <span>扰动与数据质量注入面板</span>
          <Tag color="blue">当前版本 rev {currentRevision}</Tag>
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
              type={presetKey === p.key ? "primary" : "default"}
              onClick={() => applyPreset(p.key)}
            >
              {p.label}
            </Button>
          ))}
        </Space>

        <Row gutter={[8, 8]}>
          <Col xs={12} md={6}>
            <Typography.Text type="secondary" style={{ fontSize: 11 }}>
              事件编号 (event_id)
            </Typography.Text>
            <Input
              size="small"
              aria-label="事件编号"
              value={eventId}
              onChange={(e) => setEventId(e.target.value)}
            />
          </Col>
          <Col xs={12} md={6}>
            <Typography.Text type="secondary" style={{ fontSize: 11 }}>
              目标实体 (target_id)
            </Typography.Text>
            <Input
              size="small"
              aria-label="目标实体"
              value={targetId}
              onChange={(e) => setTargetId(e.target.value)}
            />
          </Col>
          <Col xs={12} md={6}>
            <Typography.Text type="secondary" style={{ fontSize: 11 }}>
              注入时刻 (min)
            </Typography.Text>
            <InputNumber
              size="small"
              style={{ width: "100%" }}
              min={0}
              value={startMin}
              onChange={(v) => setStartMin(typeof v === "number" ? v : 0)}
            />
          </Col>
          {kind === "disturbance" ? (
            <Col xs={12} md={6}>
              <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                持续时长 / 幅度 ({unit})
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
              <Typography.Text type="secondary" style={{ fontSize: 11 }}>
                字段与观测值 ({field})
              </Typography.Text>
              <Input
                size="small"
                aria-label="观测值"
                value={value}
                onChange={(e) => setValue(e.target.value)}
              />
            </Col>
          )}
        </Row>

        {kind === "disturbance" && (
          <Select
            aria-label="扰动类型"
            size="small"
            style={{ width: 220 }}
            value={eventType}
            onChange={(val: string) => {
              setEventType(val);
              setUnit(DISTURBANCE_UNITS[val] ?? "charger_count");
            }}
            options={[
              { value: "charger_outage", label: "charger_outage" },
              { value: "travel_time_surge", label: "travel_time_surge" },
              { value: "urgent_task_surge", label: "urgent_task_surge" },
              { value: "vehicle_delay", label: "vehicle_delay" },
            ]}
          />
        )}

        {submitError && (
          <Alert type="error" showIcon title="命令提交异常" description={submitError} />
        )}

        <Space wrap>
          <Button
            type="primary"
            size="small"
            loading={submitting}
            disabled={disabled}
            data-testid="submit-command-btn"
            onClick={() => void handleSubmit()}
          >
            发送幂等命令 ({kind === "disturbance" ? "disturbance.inject" : "observation.ingest"})
          </Button>
          <Button
            size="small"
            danger={useStaleRevision}
            disabled={disabled}
            data-testid="toggle-stale-rev-btn"
            onClick={() => setUseStaleRevision((prev) => !prev)}
          >
            {useStaleRevision ? "将发送过期版本号 (rev+99)" : "模拟版本号冲突"}
          </Button>
        </Space>
      </Space>
    </Card>
  );
}
