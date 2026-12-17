// Ported and adapted from PortDB (优秀开源项目/PortDB/frontend/src/hud.tsx), Apache-2.0.
// Replay control strip with run selector, Live/Pause/1x-60x speed, and generation-guarded scrubber.

import { CaretRightOutlined, PauseOutlined, ReloadOutlined, WifiOutlined } from "@ant-design/icons";
import { Button, Select, Space, Tag, Typography } from "antd";
import { useEffect, useState } from "react";

import { useWorldSelect, worldStore } from "@/features/world";
import type { Run } from "@/shared/api/generated/run.v1";
import { policyLabel, runStatusLabel as formatRunStatus } from "@/shared/labels";

import { REPLAY_SPEEDS } from "./replayData";

export interface TimeBarProps {
  runs: readonly Run[];
  runsLoading?: boolean;
  selectedRunId: string | null;
  selectedRun: Run | null;
  seekLatencyMs: number | null;
  onSelectRun: (runId: string) => void;
  onRefreshRuns: () => void;
  onSeek: (tMin: number) => void;
  onGoLive: () => void;
  onTogglePlay: () => void;
  onChangeSpeed: (speed: number) => void;
}

function runStatusLabel(run: Run): string {
  return `${run.run_id} · ${run.scenario_id} · ${policyLabel(run.policy)} (${run.sim_time_min.toFixed(0)}/${run.shift_length_min} 分钟)`;
}

export function TimeBar({
  runs,
  runsLoading = false,
  selectedRunId,
  selectedRun,
  seekLatencyMs,
  onSelectRun,
  onRefreshRuns,
  onSeek,
  onGoLive,
  onTogglePlay,
  onChangeSpeed,
}: TimeBarProps) {
  const mode = useWorldSelect((_s, store) => store.mode);
  const speed = useWorldSelect((_s, store) => store.clock.speed);
  const paused = useWorldSelect((_s, store) => store.clock.paused);
  const liveT = useWorldSelect((_s, store) => store.liveT);
  const lastSeq = useWorldSelect((s) => s.lastSeq);

  const [dragT, setDragT] = useState<number | null>(null);
  const [tickT, setTickT] = useState<number>(0);

  useEffect(() => {
    if (paused) {
      return;
    }
    const timer = setInterval(() => {
      setTickT(worldStore.simNow());
    }, 100);
    return () => clearInterval(timer);
  }, [paused, speed, selectedRunId]);

  const maxT = Math.max(
    1,
    selectedRun?.shift_length_min ?? 480,
    selectedRun?.sim_time_min ?? 0,
    liveT,
  );
  const clockT = paused ? worldStore.simNow() : Math.max(tickT, worldStore.simNow());
  const currentT = dragT !== null ? dragT : Math.min(maxT, Math.max(0, clockT));
  const isLive = mode === "live";
  const canGoLive = selectedRun?.status === "running" || selectedRun?.running === true;

  const commitDrag = (nextT: number | null) => {
    if (nextT !== null) {
      setDragT(null);
      setTickT(nextT);
      onSeek(nextT);
    }
  };

  return (
    <div
      data-testid="replay-timebar"
      style={{
        display: "flex",
        flexDirection: "column",
        gap: 10,
        padding: "12px 16px",
        background: "#ffffff",
        border: "1px solid #e2e8f0",
        borderRadius: 8,
      }}
    >
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 8,
        }}
      >
        <Space wrap size={8} style={{ width: "100%" }}>
          <Typography.Text strong style={{ flexShrink: 0 }}>
            运行选择：
          </Typography.Text>
          <Select
            aria-label="运行选择"
            data-testid="run-selector"
            style={{ width: "min(340px, 100%)", minWidth: 0 }}
            loading={runsLoading}
            placeholder="请选择模拟运行"
            value={selectedRunId ?? undefined}
            onChange={(value) => onSelectRun(value)}
            options={runs.map((r) => ({
              value: r.run_id,
              label: runStatusLabel(r),
            }))}
          />
          <Button
            icon={<ReloadOutlined />}
            size="small"
            onClick={onRefreshRuns}
            aria-label="刷新运行列表"
          >
            刷新
          </Button>
          {selectedRun && (
            <Tag color={selectedRun.running ? "processing" : "default"}>
              {formatRunStatus(selectedRun.status)} · 已记录 {lastSeq} 条事件
            </Tag>
          )}
        </Space>

        <Space wrap size={6}>
          <Button
            size="small"
            type={isLive ? "primary" : "default"}
            icon={<WifiOutlined />}
            disabled={!selectedRunId || (!canGoLive && !isLive)}
            onClick={onGoLive}
          >
            实时跟踪 (LIVE)
          </Button>
          <Button
            size="small"
            icon={paused ? <CaretRightOutlined /> : <PauseOutlined />}
            disabled={!selectedRunId}
            onClick={onTogglePlay}
          >
            {paused ? "播放" : "暂停"}
          </Button>
          {REPLAY_SPEEDS.map((sp) => (
            <Button
              key={sp}
              size="small"
              type={speed === sp ? "primary" : "default"}
              disabled={!selectedRunId}
              onClick={() => onChangeSpeed(sp)}
            >
              {sp}x
            </Button>
          ))}
        </Space>
      </div>

      <div style={{ display: "flex", flexWrap: "wrap", alignItems: "center", gap: 10 }}>
        <Tag color={isLive ? "green" : "blue"} style={{ marginInlineEnd: 0 }}>
          {isLive ? "实时直播" : "历史回放"}
        </Tag>
        <input
          type="range"
          aria-label="时间轴拖动"
          data-testid="replay-scrubber"
          min={0}
          max={maxT}
          step={0.5}
          disabled={!selectedRunId}
          value={currentT}
          onChange={(e) => setDragT(Number(e.target.value))}
          onPointerUp={() => commitDrag(dragT)}
          onMouseUp={() => commitDrag(dragT)}
          onKeyUp={() => commitDrag(dragT)}
          onBlur={() => commitDrag(dragT)}
          style={{
            flex: "1 1 160px",
            minWidth: 120,
            cursor: selectedRunId ? "pointer" : "not-allowed",
          }}
        />
        <Typography.Text
          code
          data-testid="replay-clock-readout"
          style={{ minWidth: 120, textAlign: "right" }}
        >
          T+{currentT.toFixed(1)}m / {maxT.toFixed(0)}m
        </Typography.Text>
        {seekLatencyMs !== null && (
          <Tag color={seekLatencyMs < 1000 ? "success" : "warning"} data-testid="seek-latency-tag">
            跳转耗时 {seekLatencyMs.toFixed(0)} ms
          </Tag>
        )}
      </div>
    </div>
  );
}
