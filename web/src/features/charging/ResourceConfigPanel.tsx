import {
  CheckCircleOutlined,
  CopyOutlined,
  DeleteOutlined,
  DownloadOutlined,
  PlusOutlined,
  SaveOutlined,
  ThunderboltOutlined,
  UploadOutlined,
} from "@ant-design/icons";
import {
  Alert,
  Button,
  Card,
  Col,
  Input,
  InputNumber,
  Row,
  Select,
  Space,
  Table,
  Tag,
  Typography,
} from "antd";
import { useState } from "react";

import type {
  ChargerConfigItem,
  ConfigDiffEntry,
  ConfigVersionResponse,
} from "@/shared/api/client";
import { configDiffFieldLabel, formatUserError } from "@/shared/labels";

import {
  chargersToCsvClient,
  type DraftCharger,
  type DraftStation,
  generateChargersBatch,
  parseChargersCsvClient,
  type ChargingConfigDraft,
  type ValidationIssue,
} from "./configValidation";

export interface ResourceConfigPanelProps {
  draft: ChargingConfigDraft;
  issues: readonly ValidationIssue[];
  versions: readonly ConfigVersionResponse[];
  selectedVersionId: string | null;
  dirtyFields?: readonly string[];
  lastSavedVersion: ConfigVersionResponse | null;
  lastSavedDiffs: readonly ConfigDiffEntry[];
  saving: boolean;
  saveError: string | null;
  onSelectVersion: (versionId: string) => void;
  onResetDefault: () => void;
  onChangeDraft: (updater: (prev: ChargingConfigDraft) => ChargingConfigDraft) => void;
  onSaveVersion: () => Promise<void>;
  onImportCsvServer: (csvText: string) => Promise<ChargerConfigItem[]>;
}

const NODE_OPTIONS = Array.from({ length: 12 }, (_, i) => {
  const id = `N${String(i).padStart(2, "0")}`;
  return { value: id, label: id };
});

export function ResourceConfigPanel({
  draft,
  issues,
  versions,
  selectedVersionId,
  dirtyFields = [],
  lastSavedVersion,
  lastSavedDiffs,
  saving,
  saveError,
  onSelectVersion,
  onResetDefault,
  onChangeDraft,
  onSaveVersion,
  onImportCsvServer,
}: ResourceConfigPanelProps) {
  const [batchStation, setBatchStation] = useState("ST01");
  const [batchNode, setBatchNode] = useState("N00");
  const [batchCount, setBatchCount] = useState(2);
  const [batchPower, setBatchPower] = useState(60);
  const [csvText, setCsvText] = useState("");
  const [csvStatus, setCsvStatus] = useState<{ type: "success" | "error"; msg: string } | null>(
    null,
  );

  const handleBatchGenerate = () => {
    const added = generateChargersBatch({
      existingCount: draft.chargers.length,
      count: Math.max(1, Math.min(32, batchCount)),
      stationId: batchStation,
      nodeId: batchNode,
      powerKw: batchPower,
      availableFromMin: 0,
      availableToMin: draft.shift_length_min,
    });
    onChangeDraft((prev) => {
      const existingStation = prev.stations.find((s) => s.station_id === batchStation);
      const nextChargers = [...prev.chargers, ...added];
      const neededCap = nextChargers
        .filter((c) => c.station_id === batchStation)
        .reduce((sum, c) => sum + c.power_kw, 0);
      const nextStations: DraftStation[] = existingStation
        ? prev.stations.map((s) =>
            s.station_id === batchStation
              ? { ...s, max_power_kw: Math.max(s.max_power_kw, neededCap) }
              : s,
          )
        : [
            ...prev.stations,
            {
              _key: `st-${batchStation}-${prev.stations.length}`,
              station_id: batchStation,
              node_id: batchNode,
              max_power_kw: neededCap,
            },
          ];
      return { ...prev, chargers: nextChargers, stations: nextStations };
    });
  };

  const handleAddCharger = () => {
    const added = generateChargersBatch({
      existingCount: draft.chargers.length,
      count: 1,
      stationId: draft.stations[0]?.station_id ?? "ST01",
      nodeId: draft.stations[0]?.node_id ?? "N00",
      powerKw: 60,
      availableFromMin: 0,
      availableToMin: draft.shift_length_min,
    });
    onChangeDraft((prev) => ({
      ...prev,
      chargers: [...prev.chargers, ...added],
      stations: prev.stations.map((s, i) =>
        i === 0 ? { ...s, max_power_kw: s.max_power_kw + 60 } : s,
      ),
    }));
  };

  const handleDeleteCharger = (idx: number) => {
    onChangeDraft((prev) => ({
      ...prev,
      chargers: prev.chargers.filter((_, i) => i !== idx),
    }));
  };

  const handleCsvImport = async () => {
    const local = parseChargersCsvClient(csvText);
    if (local.error) {
      setCsvStatus({ type: "error", msg: local.error });
      return;
    }
    try {
      const validated = await onImportCsvServer(csvText);
      onChangeDraft((prev) => {
        const stationIds = Array.from(new Set(validated.map((c) => c.station_id))).sort();
        const nextStations: DraftStation[] = stationIds.map((sid, idx) => {
          const group = validated.filter((c) => c.station_id === sid);
          return {
            _key: `imp-st-${sid}-${idx}`,
            station_id: sid,
            node_id: group[0]?.node_id ?? "N00",
            max_power_kw: group.reduce((sum, c) => sum + c.power_kw, 0),
          };
        });
        const nextChargers: DraftCharger[] = validated.map((c, idx) => ({
          ...c,
          _key: `imp-ch-${c.charger_id}-${idx}`,
        }));
        return { ...prev, chargers: nextChargers, stations: nextStations };
      });
      setCsvStatus({
        type: "success",
        msg: `已通过前后端双重校验并导入 ${validated.length} 台充电桩（仅更新本地草稿，未自动保存新版本）。`,
      });
    } catch (err) {
      setCsvStatus({
        type: "error",
        msg: formatUserError(err, "CSV 导入校验失败，请检查文件格式与数值范围。"),
      });
    }
  };

  const handleExportCsv = () => {
    const content = chargersToCsvClient(draft.chargers);
    setCsvText(content);
    if (typeof URL.createObjectURL === "function") {
      const blob = new Blob([content], { type: "text/csv;charset=utf-8;" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `${selectedVersionId ?? "charging-config"}-chargers.csv`;
      a.click();
      URL.revokeObjectURL(url);
    }
    setCsvStatus({ type: "success", msg: `已导出 ${draft.chargers.length} 台充电桩 CSV。` });
  };

  return (
    <Space orientation="vertical" size={14} style={{ width: "100%" }}>
      <Card
        size="small"
        data-testid="config-version-bar"
        title="配置版本管理（每次保存自动生成新版本编号，旧版本永久保留、互不覆盖）"
        extra={
          <Space wrap>
            <Button size="small" icon={<CopyOutlined />} onClick={onResetDefault}>
              恢复默认设置
            </Button>
            <Button
              size="small"
              type="primary"
              icon={<SaveOutlined />}
              loading={saving}
              data-testid="save-config-btn"
              onClick={() => void onSaveVersion()}
            >
              保存新配置版本
            </Button>
          </Space>
        }
      >
        <Space wrap size={10} align="center" style={{ width: "100%", minWidth: 0 }}>
          <Typography.Text strong>载入历史版本：</Typography.Text>
          <Select
            aria-label="历史配置版本"
            data-testid="config-version-select"
            size="small"
            showSearch
            style={{ width: "min(300px, 100%)", minWidth: 0 }}
            placeholder="选择已保存的配置版本"
            value={selectedVersionId ?? undefined}
            onChange={onSelectVersion}
            options={versions.map((v) => ({
              value: v.config_version_id,
              label: `${v.config_version_id} (v${v.version} · ${v.chargers.length} 台桩 · ${v.tariff.length} 时段)`,
            }))}
          />
          <Input
            aria-label="版本备注"
            size="small"
            style={{ width: "min(260px, 100%)", minWidth: 0 }}
            placeholder="版本变更说明（选填）"
            value={draft.notes}
            onChange={(e) => onChangeDraft((prev) => ({ ...prev, notes: e.target.value }))}
          />
          {selectedVersionId === null ? (
            <Tag color="default" data-testid="config-draft-status">
              本地未保存草稿（尚未绑定历史版本）
            </Tag>
          ) : dirtyFields.length === 0 ? (
            <Tag color="green" data-testid="config-draft-status">
              与已保存版本 {selectedVersionId} 一致
            </Tag>
          ) : (
            <Tag color="gold" data-testid="config-draft-status">
              有未保存改动（相对 {selectedVersionId}：{dirtyFields.join("、")}）
            </Tag>
          )}
        </Space>
      </Card>

      {issues.length > 0 && (
        <Alert
          type="error"
          showIcon
          data-testid="config-validation-alert"
          title={`配置校验未通过（共 ${issues.length} 项问题）`}
          description={issues.map((i) => i.message).join("；")}
        />
      )}

      {saveError && <Alert type="error" showIcon title="保存失败" description={saveError} />}

      {lastSavedVersion && (
        <Alert
          type="success"
          showIcon
          data-testid="config-saved-banner"
          title={`已保存新配置版本 ${lastSavedVersion.config_version_id} (v${lastSavedVersion.version})`}
          description={
            lastSavedDiffs.length > 0 ? (
              <div data-testid="config-diff-list">
                <Typography.Text strong>
                  相对上一版本变更项 ({lastSavedDiffs.length})：
                </Typography.Text>
                {lastSavedDiffs.map((d) => (
                  <Tag key={d.field} color="blue" style={{ marginLeft: 6 }}>
                    {configDiffFieldLabel(d.field)}
                  </Tag>
                ))}
              </div>
            ) : (
              "已创建首个配置版本，可在「调度台」创建模拟运行时填入该版本号使用。"
            )
          }
        />
      )}

      <Card
        size="small"
        data-testid="chargers-table-card"
        title={`充电桩清单 (${draft.chargers.length} 台) 与批量添加`}
        extra={
          <Space wrap size={6}>
            <Typography.Text type="secondary" style={{ fontSize: 12 }}>
              批量添加：
            </Typography.Text>
            <Input
              size="small"
              aria-label="批量站号"
              style={{ width: 72 }}
              value={batchStation}
              onChange={(e) => setBatchStation(e.target.value)}
            />
            <Select
              size="small"
              aria-label="批量节点"
              style={{ width: 74 }}
              value={batchNode}
              onChange={setBatchNode}
              options={NODE_OPTIONS}
            />
            <InputNumber
              size="small"
              aria-label="批量数量"
              min={1}
              max={32}
              style={{ width: 60 }}
              value={batchCount}
              onChange={(v) => setBatchCount(typeof v === "number" ? v : 1)}
            />
            <InputNumber
              size="small"
              aria-label="批量功率"
              min={10}
              max={500}
              style={{ width: 72 }}
              value={batchPower}
              onChange={(v) => setBatchPower(typeof v === "number" ? v : 60)}
            />
            <Button
              size="small"
              icon={<ThunderboltOutlined />}
              data-testid="batch-generate-btn"
              onClick={handleBatchGenerate}
            >
              批量添加充电桩
            </Button>
            <Button size="small" icon={<PlusOutlined />} onClick={handleAddCharger}>
              新增单桩
            </Button>
          </Space>
        }
      >
        <Table<DraftCharger>
          rowKey="_key"
          size="small"
          pagination={false}
          scroll={{ x: 820 }}
          dataSource={draft.chargers}
          columns={[
            {
              title: "桩编号",
              width: 110,
              render: (_v, _r, idx) => (
                <Input
                  size="small"
                  aria-label={`桩编号-${idx}`}
                  value={draft.chargers[idx]!.charger_id}
                  onChange={(e) =>
                    onChangeDraft((prev) => ({
                      ...prev,
                      chargers: prev.chargers.map((c, i) =>
                        i === idx ? { ...c, charger_id: e.target.value } : c,
                      ),
                    }))
                  }
                />
              ),
            },
            {
              title: "所属充电站",
              width: 112,
              render: (_v, _r, idx) => (
                <Input
                  size="small"
                  aria-label={`所属站-${idx}`}
                  value={draft.chargers[idx]!.station_id}
                  onChange={(e) =>
                    onChangeDraft((prev) => ({
                      ...prev,
                      chargers: prev.chargers.map((c, i) =>
                        i === idx ? { ...c, station_id: e.target.value } : c,
                      ),
                    }))
                  }
                />
              ),
            },
            {
              title: "所在节点",
              width: 96,
              render: (_v, _r, idx) => (
                <Select
                  size="small"
                  aria-label={`节点-${idx}`}
                  style={{ width: 82 }}
                  value={draft.chargers[idx]!.node_id}
                  onChange={(val: string) =>
                    onChangeDraft((prev) => ({
                      ...prev,
                      chargers: prev.chargers.map((c, i) =>
                        i === idx ? { ...c, node_id: val } : c,
                      ),
                    }))
                  }
                  options={NODE_OPTIONS}
                />
              ),
            },
            {
              title: "充电功率 (kW)",
              width: 120,
              render: (_v, _r, idx) => (
                <InputNumber
                  size="small"
                  aria-label={`功率-${idx}`}
                  style={{ width: 90 }}
                  value={draft.chargers[idx]!.power_kw}
                  onChange={(val) =>
                    onChangeDraft((prev) => ({
                      ...prev,
                      chargers: prev.chargers.map((c, i) =>
                        i === idx ? { ...c, power_kw: typeof val === "number" ? val : -1 } : c,
                      ),
                    }))
                  }
                />
              ),
            },
            {
              title: "可用时段 (分钟)",
              width: 170,
              render: (_v, _r, idx) => (
                <Space.Compact size="small">
                  <InputNumber
                    aria-label={`起始-${idx}`}
                    style={{ width: 70 }}
                    value={draft.chargers[idx]!.available_from_min}
                    onChange={(val) =>
                      onChangeDraft((prev) => ({
                        ...prev,
                        chargers: prev.chargers.map((c, i) =>
                          i === idx
                            ? { ...c, available_from_min: typeof val === "number" ? val : 0 }
                            : c,
                        ),
                      }))
                    }
                  />
                  <InputNumber
                    aria-label={`结束-${idx}`}
                    style={{ width: 74 }}
                    value={draft.chargers[idx]!.available_to_min}
                    onChange={(val) =>
                      onChangeDraft((prev) => ({
                        ...prev,
                        chargers: prev.chargers.map((c, i) =>
                          i === idx
                            ? { ...c, available_to_min: typeof val === "number" ? val : 480 }
                            : c,
                        ),
                      }))
                    }
                  />
                </Space.Compact>
              ),
            },
            {
              title: "操作",
              width: 72,
              render: (_v, _r, idx) => (
                <Button
                  size="small"
                  danger
                  type="text"
                  icon={<DeleteOutlined />}
                  aria-label={`删除桩-${idx}`}
                  onClick={() => handleDeleteCharger(idx)}
                />
              ),
            },
          ]}
        />
      </Card>

      <Card
        size="small"
        data-testid="stations-table-card"
        title={`充电站功率上限设置 (${draft.stations.length} 座)`}
      >
        <Table<DraftStation>
          rowKey="_key"
          size="small"
          pagination={false}
          scroll={{ x: "max-content" }}
          dataSource={draft.stations}
          columns={[
            {
              title: "充电站编号",
              render: (_v, _r, idx) => (
                <Input
                  size="small"
                  aria-label={`站编号-${idx}`}
                  value={draft.stations[idx]!.station_id}
                  onChange={(e) =>
                    onChangeDraft((prev) => ({
                      ...prev,
                      stations: prev.stations.map((s, i) =>
                        i === idx ? { ...s, station_id: e.target.value } : s,
                      ),
                    }))
                  }
                />
              ),
            },
            {
              title: "所在节点",
              render: (_v, _r, idx) => (
                <Select
                  size="small"
                  aria-label={`站节点-${idx}`}
                  style={{ width: 90 }}
                  value={draft.stations[idx]!.node_id}
                  onChange={(val: string) =>
                    onChangeDraft((prev) => ({
                      ...prev,
                      stations: prev.stations.map((s, i) =>
                        i === idx ? { ...s, node_id: val } : s,
                      ),
                    }))
                  }
                  options={NODE_OPTIONS}
                />
              ),
            },
            {
              title: "最大允许总功率 (kW)",
              render: (_v, _r, idx) => (
                <InputNumber
                  size="small"
                  aria-label={`站功率上限-${idx}`}
                  style={{ width: 130 }}
                  value={draft.stations[idx]!.max_power_kw}
                  onChange={(val) =>
                    onChangeDraft((prev) => ({
                      ...prev,
                      stations: prev.stations.map((s, i) =>
                        i === idx ? { ...s, max_power_kw: typeof val === "number" ? val : -1 } : s,
                      ),
                    }))
                  }
                />
              ),
            },
          ]}
        />
      </Card>

      <Card
        size="small"
        data-testid="csv-io-card"
        style={{ minWidth: 0, overflow: "hidden" }}
        title="CSV 批量导入 / 导出（自动检查格式与参数合法性）"
        extra={
          <Space wrap size={6}>
            <Button
              size="small"
              icon={<DownloadOutlined />}
              data-testid="export-csv-btn"
              onClick={handleExportCsv}
            >
              导出当前 CSV
            </Button>
            <Button
              size="small"
              type="primary"
              ghost
              icon={<UploadOutlined />}
              data-testid="import-csv-btn"
              onClick={() => void handleCsvImport()}
            >
              检查并导入 CSV
            </Button>
          </Space>
        }
      >
        <Row gutter={[12, 10]}>
          <Col xs={24} md={18}>
            <Input.TextArea
              rows={4}
              aria-label="充电桩 CSV 文本"
              placeholder="charger_id,station_id,node_id,power_kw,available_from_min,available_to_min"
              value={csvText}
              onChange={(e) => setCsvText(e.target.value)}
            />
            <Typography.Text
              type="secondary"
              style={{ display: "block", fontSize: 11, marginTop: 4 }}
            >
              列顺序：桩编号, 所属充电站, 节点, 功率(kW), 可用起(分钟),
              可用止(分钟)；也可先点「导出当前 CSV」作为模板修改。
            </Typography.Text>
          </Col>
          <Col xs={24} md={6} style={{ minWidth: 0 }}>
            <Space orientation="vertical" size={8} style={{ width: "100%", minWidth: 0 }}>
              <input
                type="file"
                accept=".csv,text/csv"
                aria-label="上传 CSV 文件"
                style={{ maxWidth: "100%", width: "100%", minWidth: 0 }}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) {
                    const reader = new FileReader();
                    reader.onload = () =>
                      setCsvText(typeof reader.result === "string" ? reader.result : "");
                    reader.readAsText(f);
                  }
                }}
              />
              {csvStatus && (
                <Alert
                  type={csvStatus.type}
                  showIcon
                  icon={csvStatus.type === "success" ? <CheckCircleOutlined /> : undefined}
                  title={csvStatus.msg}
                />
              )}
            </Space>
          </Col>
        </Row>
      </Card>
    </Space>
  );
}
