import { ThunderboltOutlined } from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { Alert, Button, Card, Space, Tag, Typography } from "antd";
import { useCallback, useMemo, useState } from "react";

import {
  ChargingPlaygroundPanel,
  DEFAULT_CHARGING_DRAFT,
  type ChargingConfigDraft,
  diffChargingConfigDraft,
  draftFromVersion,
  findConfigVersion,
  ResourceConfigPanel,
  TariffEditorPanel,
  validateChargingConfigDraft,
  WeightsPresetPanel,
} from "@/features/charging";
import {
  ApiError,
  type ConfigDiffEntry,
  type ConfigVersionResponse,
  createConfig,
  importChargersCsv,
  listConfigs,
  openSession,
} from "@/shared/api/client";
import { formatUserError } from "@/shared/labels";
import { usePageTitle } from "@/shared/usePageTitle";

export function ChargingPage() {
  usePageTitle("充电配置");

  const [draft, setDraft] = useState<ChargingConfigDraft>(DEFAULT_CHARGING_DRAFT);
  const [selectedVersionId, setSelectedVersionId] = useState<string | null>(null);
  const [lastSavedVersion, setLastSavedVersion] = useState<ConfigVersionResponse | null>(null);
  const [lastSavedDiffs, setLastSavedDiffs] = useState<ConfigDiffEntry[]>([]);
  const [saving, setSaving] = useState(false);
  const [saveError, setSaveError] = useState<string | null>(null);

  const versionsQuery = useQuery({
    queryKey: ["configs"],
    queryFn: () => listConfigs(50),
    retry: 1,
  });

  const versions = useMemo(
    () => (Array.isArray(versionsQuery.data) ? versionsQuery.data : []),
    [versionsQuery.data],
  );

  const issues = useMemo(() => validateChargingConfigDraft(draft), [draft]);
  const baseVersion = useMemo(
    () => (selectedVersionId ? findConfigVersion(versions, selectedVersionId) : null),
    [versions, selectedVersionId],
  );
  const dirtyFields = useMemo(
    () => (baseVersion ? diffChargingConfigDraft(baseVersion, draft) : []),
    [baseVersion, draft],
  );

  const runWithSession = useCallback(async <T,>(fn: () => Promise<T>): Promise<T> => {
    try {
      return await fn();
    } catch (err) {
      if (err instanceof ApiError && err.needsSession) {
        await openSession();
        return await fn();
      }
      throw err;
    }
  }, []);

  const handleSelectVersion = useCallback(
    (versionId: string) => {
      const found = findConfigVersion(versions, versionId);
      if (found) {
        setSelectedVersionId(found.config_version_id);
        setDraft(draftFromVersion(found));
        setSaveError(null);
      }
    },
    [versions],
  );

  const handleSaveVersion = useCallback(async () => {
    setSaving(true);
    setSaveError(null);
    try {
      const res = await runWithSession(() =>
        createConfig({
          shift_length_min: draft.shift_length_min,
          stations: draft.stations,
          chargers: draft.chargers,
          tariff: draft.tariff,
          weights: draft.weights,
          notes: draft.notes.trim() ? draft.notes.trim() : null,
        }),
      );
      setSelectedVersionId(res.version.config_version_id);
      setLastSavedVersion(res.version);
      setLastSavedDiffs(res.diffs);
      await versionsQuery.refetch();
    } catch (err) {
      setSaveError(formatUserError(err, "保存配置版本失败，请检查参数设置后重试。"));
    } finally {
      setSaving(false);
    }
  }, [draft, runWithSession, versionsQuery]);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <div className="page-header-row">
        <Space wrap align="center" size={10}>
          <Typography.Title level={2}>充电配置</Typography.Title>
          {selectedVersionId ? (
            <Tag color={dirtyFields.length > 0 ? "gold" : "green"}>
              基准版本 {selectedVersionId}
              {dirtyFields.length > 0 ? ` · 未保存改动 (${dirtyFields.length})` : " · 已同步"}
            </Tag>
          ) : (
            <Tag>本地草稿（未保存）</Tag>
          )}
        </Space>
        <TagLine count={draft.chargers.length} stations={draft.stations.length} />
      </div>

      {versionsQuery.isError && (
        <Alert
          type="error"
          showIcon
          title="配置版本列表读取失败"
          description={formatUserError(versionsQuery.error, "无法读取历史配置版本，请重试。")}
          action={
            <Button size="small" onClick={() => void versionsQuery.refetch()}>
              重试
            </Button>
          }
        />
      )}

      <section data-testid="charging-zone-resources" aria-label="资源与站点约束">
        <Typography.Text
          strong
          type="secondary"
          style={{ display: "block", fontSize: 12, marginBottom: 6 }}
        >
          分区 1 ·
          版本管理、充电站与充电桩资源（修改仅保存在本地草稿，点击「保存新配置版本」生成正式版本，历史版本永久保留）
        </Typography.Text>
        <Card size="small">
          <ResourceConfigPanel
            draft={draft}
            issues={issues}
            versions={versions}
            selectedVersionId={selectedVersionId}
            dirtyFields={dirtyFields}
            lastSavedVersion={lastSavedVersion}
            lastSavedDiffs={lastSavedDiffs}
            saving={saving}
            saveError={saveError}
            onSelectVersion={handleSelectVersion}
            onResetDefault={() => {
              setDraft(DEFAULT_CHARGING_DRAFT);
              setSelectedVersionId(null);
              setSaveError(null);
            }}
            onChangeDraft={setDraft}
            onSaveVersion={handleSaveVersion}
            onImportCsvServer={async (csvText) => {
              const res = await runWithSession(() => importChargersCsv(csvText));
              return res.chargers;
            }}
          />
        </Card>
      </section>

      <section data-testid="charging-zone-tariff" aria-label="分时电价方案">
        <Typography.Text
          strong
          type="secondary"
          style={{ display: "block", fontSize: 12, marginBottom: 6 }}
        >
          分区 2 · 分时电价设置（按不同时段设置电费单价，与班次时长联动并实时用于电费计算与试算）
        </Typography.Text>
        <TariffEditorPanel
          tariff={draft.tariff}
          shiftLengthMin={draft.shift_length_min}
          onChangeTariff={(tariff, nextShift) =>
            setDraft((prev) => ({
              ...prev,
              tariff,
              shift_length_min: nextShift ?? prev.shift_length_min,
            }))
          }
        />
      </section>

      <section data-testid="charging-zone-weights" aria-label="目标权重配置">
        <Typography.Text
          strong
          type="secondary"
          style={{ display: "block", fontSize: 12, marginBottom: 6 }}
        >
          分区 3 ·
          调度目标权重设置（调节准时、电费、排队与安全余量的优先程度，修改同步用于下方试算）
        </Typography.Text>
        <WeightsPresetPanel
          weights={draft.weights}
          onChangeWeights={(weights) => setDraft((prev) => ({ ...prev, weights }))}
        />
      </section>

      <section data-testid="charging-zone-playground" aria-label="在线试算与对比">
        <Typography.Text
          strong
          type="secondary"
          style={{ display: "block", fontSize: 12, marginBottom: 6 }}
        >
          分区 4 · 在线充电试算与多算法对比（使用当前草稿快速演练充电排班，不影响已保存的历史版本）
        </Typography.Text>
        <ChargingPlaygroundPanel draft={draft} runWithSession={runWithSession} />
      </section>
    </div>
  );
}

function TagLine({ count, stations }: { count: number; stations: number }) {
  return (
    <Typography.Text type="secondary">
      <ThunderboltOutlined /> {stations} 座充电站 · {count} 台充电桩
    </Typography.Text>
  );
}
