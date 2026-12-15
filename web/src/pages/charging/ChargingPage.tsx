import { ThunderboltOutlined } from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { Card, Space, Typography } from "antd";
import { useCallback, useMemo, useState } from "react";

import {
  ChargingPlaygroundPanel,
  DEFAULT_CHARGING_DRAFT,
  type ChargingConfigDraft,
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
      setSaveError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  }, [draft, runWithSession, versionsQuery]);

  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 14 }}>
      <Space style={{ justifyContent: "space-between", width: "100%" }}>
        <Typography.Title level={2} style={{ margin: 0 }}>
          充电配置
        </Typography.Title>
        <TagLine count={draft.chargers.length} stations={draft.stations.length} />
      </Space>

      <Card size="small">
        <ResourceConfigPanel
          draft={draft}
          issues={issues}
          versions={versions}
          selectedVersionId={selectedVersionId}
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

      <WeightsPresetPanel
        weights={draft.weights}
        onChangeWeights={(weights) => setDraft((prev) => ({ ...prev, weights }))}
      />

      <ChargingPlaygroundPanel draft={draft} runWithSession={runWithSession} />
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
