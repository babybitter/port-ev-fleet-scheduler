import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Providers } from "@/app/providers";
import { ChargingPage } from "@/pages/charging/ChargingPage";

import {
  chargersToCsvClient,
  CSV_HEADER,
  DEFAULT_CHARGING_DRAFT,
  diffChargingConfigDraft,
  draftFromVersion,
  findConfigVersion,
  generateChargersBatch,
  parseChargersCsvClient,
  validateChargingConfigDraft,
} from "./configValidation";

describe("charging configValidation & ResourceConfigPanel", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("validates negative power, empty chargers, inverted/overlapping windows, station cap, and zero weights", () => {
    expect(validateChargingConfigDraft(DEFAULT_CHARGING_DRAFT)).toEqual([]);

    const emptyIssues = validateChargingConfigDraft({
      ...DEFAULT_CHARGING_DRAFT,
      chargers: [],
    });
    expect(emptyIssues.some((i) => i.message.includes("至少需要配置 1 台"))).toBe(true);

    const badDraft = {
      ...DEFAULT_CHARGING_DRAFT,
      stations: [
        { _key: "st-1", station_id: "ST01", node_id: "N00", max_power_kw: 50 },
        { _key: "st-2", station_id: "ST01", node_id: "N00", max_power_kw: -5 },
        { _key: "st-3", station_id: "BAD ID", node_id: "BAD NODE", max_power_kw: 100 },
      ],
      chargers: [
        {
          _key: "c-1",
          charger_id: "C01",
          station_id: "ST01",
          node_id: "N00",
          power_kw: -10,
          available_from_min: 200,
          available_to_min: 100,
        },
        {
          _key: "c-2",
          charger_id: "C01",
          station_id: "ST01",
          node_id: "N00",
          power_kw: 80,
          available_from_min: 500,
          available_to_min: 520,
        },
        {
          _key: "c-3",
          charger_id: "BAD ID",
          station_id: "ST_MISSING",
          node_id: "N05",
          power_kw: 60,
          available_from_min: -5,
          available_to_min: 10,
        },
        {
          _key: "c-4",
          charger_id: "C04",
          station_id: "ST01",
          node_id: "N05",
          power_kw: 60,
          available_from_min: 0,
          available_to_min: 480,
        },
      ],
      tariff: [
        { seq: 0, start_min: 0, end_min: 250, price_per_kwh: -1, period_type: "valley" as const },
        { seq: 1, start_min: 240, end_min: 480, price_per_kwh: 1.0, period_type: "peak" as const },
      ],
      weights: {
        tardiness: 0,
        queue_wait: 0,
        energy: 0,
        unfinished: 0,
        reserve_penalty: 0,
        energy_cost: 0,
        peak_power: 0,
        plan_deviation: 0,
      },
    };
    const issues = validateChargingConfigDraft(badDraft);
    expect(issues.some((i) => i.message.includes("重复"))).toBe(true);
    expect(issues.some((i) => i.message.includes("额定功率必须大于 0"))).toBe(true);
    expect(issues.some((i) => i.message.includes("倒置"))).toBe(true);
    expect(issues.some((i) => i.message.includes("超出该站最大功率上限"))).toBe(true);
    expect(issues.some((i) => i.message.includes("重叠"))).toBe(true);
    expect(issues.some((i) => i.message.includes("权重大于 0"))).toBe(true);
  });

  it("reports inverted and out-of-shift tariff windows, uncovered gaps, and negative weights", () => {
    const base = DEFAULT_CHARGING_DRAFT;
    const inverted = validateChargingConfigDraft({
      ...base,
      tariff: [
        { seq: 0, start_min: 200, end_min: 100, price_per_kwh: 0.4, period_type: "valley" },
        { seq: 1, start_min: 100, end_min: 600, price_per_kwh: 1.0, period_type: "peak" },
      ],
    });
    expect(inverted.some((i) => i.message.includes("倒置"))).toBe(true);
    expect(inverted.some((i) => i.message.includes("超出班次"))).toBe(true);

    const gap = validateChargingConfigDraft({
      ...base,
      tariff: [
        { seq: 0, start_min: 30, end_min: 200, price_per_kwh: 0.4, period_type: "valley" },
        { seq: 1, start_min: 200, end_min: 400, price_per_kwh: 1.0, period_type: "peak" },
      ],
    });
    expect(gap.some((i) => i.message.includes("完整覆盖"))).toBe(true);

    const negativeWeight = validateChargingConfigDraft({
      ...base,
      weights: { ...base.weights, energy_cost: -1 },
    });
    expect(negativeWeight.some((i) => i.message.includes("不能为负数"))).toBe(true);

    const badShift = validateChargingConfigDraft({ ...base, shift_length_min: 0 });
    expect(badShift.some((i) => i.message.includes("班次时长必须大于 0"))).toBe(true);
  });

  it("parses/exports CSV and batch-generates chargers cleanly", () => {
    const csv = chargersToCsvClient(DEFAULT_CHARGING_DRAFT.chargers);
    const parsed = parseChargersCsvClient(csv);
    expect(parsed.error).toBeNull();
    expect(parsed.chargers).toHaveLength(3);
    expect(parseChargersCsvClient("bad,header\n1,2").error).toContain("表头");
    expect(
      parseChargersCsvClient(
        "charger_id,station_id,node_id,power_kw,available_from_min,available_to_min\nC01,ST01,N00,notnum,0,480",
      ).error,
    ).toContain("非法数字");

    const batch = generateChargersBatch({
      existingCount: 3,
      count: 2,
      stationId: "ST01",
      nodeId: "N00",
      powerKw: 60,
      availableFromMin: 0,
      availableToMin: 480,
    });
    expect(batch.map((c) => c.charger_id)).toEqual(["C04", "C05"]);
  });

  it("finds saved versions and rebuilds editable drafts with stable keys and default weights", () => {
    expect(findConfigVersion([], "missing")).toBeNull();
    const base = {
      ...DEFAULT_CHARGING_DRAFT,
      config_version_id: "CFG-V0001-AAA111",
      kind: "objective_weights",
      version: 1,
      created_by: "operator",
      created_at: "2026-12-15T00:00:00Z",
    };
    expect(findConfigVersion([base], "CFG-V0001-AAA111")).toBe(base);
    expect(findConfigVersion([base], "CFG-V0002-ZZZ999")).toBeNull();

    const rebuilt = draftFromVersion({
      ...base,
      weights: {},
      notes: null,
      stations: [],
      chargers: [],
      tariff: [],
    });
    expect(rebuilt.stations).toEqual([]);
    expect(rebuilt.chargers).toEqual([]);
    expect(rebuilt.tariff).toEqual([]);
    expect(rebuilt.notes).toBe("");
    expect(rebuilt.weights).toEqual({
      tardiness: 10,
      queue_wait: 2,
      energy: 1.5,
      unfinished: 50,
      reserve_penalty: 100,
      energy_cost: 1.0,
      peak_power: 0.5,
      plan_deviation: 0.5,
    });
  });

  it("blocks invalid negative power, saves immutable versions with diffs, and imports/exports CSV on ChargingPage", async () => {
    const savedVersions: Array<Record<string, unknown>> = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const raw =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(raw, "http://localhost");
        if (url.pathname === "/api/v1/session") {
          return new Response(JSON.stringify({ role: "operator", csrf_token: "tok-c" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (
          url.pathname === "/api/v1/configs" &&
          (input instanceof Request ? input.method : "GET") === "GET"
        ) {
          return new Response(JSON.stringify(savedVersions), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.pathname === "/api/v1/configs/import-csv") {
          return new Response(
            JSON.stringify({
              count: 2,
              chargers: [
                {
                  charger_id: "C01",
                  station_id: "ST01",
                  node_id: "N00",
                  power_kw: 90,
                  available_from_min: 0,
                  available_to_min: 480,
                },
                {
                  charger_id: "C02",
                  station_id: "ST02",
                  node_id: "N06",
                  power_kw: 90,
                  available_from_min: 0,
                  available_to_min: 480,
                },
              ],
            }),
            { status: 200, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );

    render(
      <Providers>
        <MemoryRouter>
          <ChargingPage />
        </MemoryRouter>
      </Providers>,
    );

    // 1. Negative power is blocked by client validation
    fireEvent.change(screen.getByLabelText("功率-0"), { target: { value: "-50" } });
    await waitFor(() =>
      expect(screen.getByTestId("config-validation-alert").textContent).toContain(
        "额定功率必须大于 0",
      ),
    );

    // 2. Restore positive power & batch generate chargers
    fireEvent.change(screen.getByLabelText("功率-0"), { target: { value: "60" } });
    fireEvent.click(screen.getByTestId("batch-generate-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("chargers-table-card").textContent).toContain("5 台"),
    );

    // 3. Export CSV, reject bad CSV, and import valid CSV via server dual validation
    fireEvent.click(screen.getByTestId("export-csv-btn"));
    expect(
      (screen.getByLabelText("充电桩 CSV 文本") as HTMLTextAreaElement).value.split("\n").length,
    ).toBe(7);
    fireEvent.change(screen.getByLabelText("充电桩 CSV 文本"), { target: { value: "bad,csv" } });
    fireEvent.click(screen.getByTestId("import-csv-btn"));
    await waitFor(() => expect(screen.getByText(/CSV 至少需要包含表头和 1 行/)).toBeDefined());

    fireEvent.change(screen.getByLabelText("充电桩 CSV 文本"), {
      target: { value: `${CSV_HEADER}\nC01,ST01,N00,90,0` },
    });
    fireEvent.click(screen.getByTestId("import-csv-btn"));
    await waitFor(() => expect(screen.getByText(/列数应为 6，实际为 5/)).toBeDefined());
    fireEvent.change(screen.getByLabelText("充电桩 CSV 文本"), {
      target: {
        value: `${CSV_HEADER}\nC01,ST01,N00,90,0,480\nC02,ST02,N06,90,0,480`,
      },
    });
    fireEvent.click(screen.getByTestId("import-csv-btn"));
    await waitFor(() => expect(screen.getByText(/前后端双重校验并导入 2 台/)).toBeDefined());

    // Edit inline charger & station fields cleanly
    fireEvent.change(screen.getByLabelText("桩编号-0"), { target: { value: "C01" } });
    fireEvent.change(screen.getByLabelText("所属站-0"), { target: { value: "ST01" } });
    fireEvent.change(screen.getByLabelText("起始-0"), { target: { value: "0" } });
    fireEvent.change(screen.getByLabelText("结束-0"), { target: { value: "480" } });
    fireEvent.change(screen.getByLabelText("站编号-0"), { target: { value: "ST01" } });
    fireEvent.change(screen.getByLabelText("站功率上限-0"), { target: { value: "180" } });
    fireEvent.change(screen.getByLabelText("批量站号"), { target: { value: "ST02" } });
    fireEvent.change(screen.getByLabelText("批量数量"), { target: { value: "2" } });
    fireEvent.change(screen.getByLabelText("批量功率"), { target: { value: "60" } });

    // 4. Save immutable version V1 -> verify saved banner -> reset default -> select V1 from history
    fireEvent.click(screen.getByTestId("save-config-btn"));
    await waitFor(() => expect(screen.getByText("保存失败")).toBeDefined());

    // Now mock successful POST /api/v1/configs and GET /api/v1/configs with saved version
    savedVersions.push({
      ...DEFAULT_CHARGING_DRAFT,
      config_version_id: "CFG-V0001-AAA111",
      kind: "objective_weights",
      version: 1,
      created_by: "operator",
      created_at: "2026-12-15T00:00:00Z",
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const raw =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(raw, "http://localhost");
        if (
          url.pathname === "/api/v1/configs" &&
          (input instanceof Request ? input.method : "GET") === "POST"
        ) {
          return new Response(
            JSON.stringify({
              version: savedVersions[0],
              diff_from: null,
              diffs: [{ field: "notes", before: null, after: "V1" }],
            }),
            { status: 201, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response(JSON.stringify(savedVersions), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }),
    );

    fireEvent.click(screen.getByTestId("save-config-btn"));
    await waitFor(() => expect(screen.getByTestId("config-saved-banner")).toBeDefined());
    expect(screen.getByTestId("config-diff-list").textContent).toContain("版本备注");

    // Reset default template, add/delete charger, and load saved version from dropdown
    fireEvent.click(screen.getByRole("button", { name: /恢复默认设置/ }));
    fireEvent.click(screen.getByRole("button", { name: /新增单桩/ }));
    fireEvent.click(screen.getByLabelText("删除桩-3"));
    fireEvent.change(screen.getByLabelText("版本备注"), { target: { value: "Updated" } });

    const verCombo = screen
      .getByTestId("config-version-select")
      .querySelector("input[role='combobox']")!;
    fireEvent.mouseDown(verCombo);
    const verOpts = await screen.findAllByText(/CFG-V0001-AAA111/);
    fireEvent.click(verOpts[verOpts.length - 1]!);
    await waitFor(() =>
      expect((screen.getByLabelText("版本备注") as HTMLInputElement).value).toBe(
        "默认港区 3 站 3 桩标准配置",
      ),
    );
  }, 30_000);

  it("covers file upload, missing createObjectURL export, and invalid station id", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } }),
      ),
    );
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: undefined }));

    render(
      <Providers>
        <MemoryRouter>
          <ChargingPage />
        </MemoryRouter>
      </Providers>,
    );

    // Export without createObjectURL still fills the textarea and reports success
    fireEvent.click(screen.getByTestId("export-csv-btn"));
    await waitFor(() => expect(screen.getByText(/已导出 3 台充电桩 CSV/)).toBeDefined());

    // File upload reads the file content into the textarea
    const fileInput = screen.getByLabelText("上传 CSV 文件") as HTMLInputElement;
    const file = new File([`${CSV_HEADER}\nC01,ST01,N00,90,0,480`], "chargers.csv", {
      type: "text/csv",
    });
    Object.defineProperty(fileInput, "files", { value: [file] });
    fireEvent.change(fileInput);
    await waitFor(() =>
      expect((screen.getByLabelText("充电桩 CSV 文本") as HTMLTextAreaElement).value).toBe(
        `${CSV_HEADER}\nC01,ST01,N00,90,0,480`,
      ),
    );

    // Invalid station id is reported by client-side validation
    fireEvent.change(screen.getByLabelText("站编号-0"), { target: { value: "BAD ID" } });
    await waitFor(() =>
      expect(screen.getByTestId("config-validation-alert").textContent).toContain("充电站编号非法"),
    );
  });

  it("edits later rows, clears batch inputs, deletes chargers, and shows CSV error status", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } }),
      ),
    );
    render(
      <Providers>
        <MemoryRouter>
          <ChargingPage />
        </MemoryRouter>
      </Providers>,
    );

    // Batch generate into a brand-new station creates that station automatically
    fireEvent.change(screen.getByLabelText("批量站号"), { target: { value: "ST99" } });
    fireEvent.click(screen.getByTestId("batch-generate-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("stations-table-card").textContent).toContain("4 座"),
    );

    // Editing row 1 exercises the "other rows unchanged" branch of every column
    fireEvent.change(screen.getByLabelText("桩编号-1"), { target: { value: "C02" } });
    fireEvent.change(screen.getByLabelText("所属站-1"), { target: { value: "ST02" } });
    fireEvent.change(screen.getByLabelText("功率-1"), { target: { value: "120" } });
    fireEvent.change(screen.getByLabelText("起始-1"), { target: { value: "30" } });
    fireEvent.change(screen.getByLabelText("结束-1"), { target: { value: "450" } });
    fireEvent.change(screen.getByLabelText("站功率上限-1"), { target: { value: "240" } });
    await waitFor(() =>
      expect((screen.getByLabelText("功率-1") as HTMLInputElement).value).toBe("120"),
    );

    // Clearing batch count/power falls back to 1 / 60
    fireEvent.change(screen.getByLabelText("批量数量"), { target: { value: "" } });
    fireEvent.change(screen.getByLabelText("批量功率"), { target: { value: "" } });
    fireEvent.click(screen.getByTestId("batch-generate-btn"));
    await waitFor(() =>
      expect(screen.getByTestId("chargers-table-card").textContent).toContain("6 台"),
    );

    // Delete a charger and confirm the table shrinks
    fireEvent.click(screen.getByLabelText("删除桩-5"));
    await waitFor(() =>
      expect(screen.getByTestId("chargers-table-card").textContent).toContain("5 台"),
    );

    // A CSV error status renders with the error icon branch
    fireEvent.change(screen.getByLabelText("充电桩 CSV 文本"), { target: { value: "bad,csv" } });
    fireEvent.click(screen.getByTestId("import-csv-btn"));
    await waitFor(() => expect(screen.getByText(/CSV 至少需要包含表头和 1 行/)).toBeDefined());
  });

  it("renews session on 401, surfaces server CSV 422 errors, and saves with empty notes", async () => {
    let configPostAttempts = 0;
    const createdVersion = {
      ...DEFAULT_CHARGING_DRAFT,
      config_version_id: "CFG-V0001-RETRY1",
      kind: "objective_weights",
      version: 1,
      created_by: "operator",
      created_at: "2026-12-15T00:00:00Z",
      notes: null,
    };

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const raw =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(raw, "http://localhost");
        const method = input instanceof Request ? input.method : "GET";

        if (url.pathname === "/api/v1/session" && method === "POST") {
          return new Response(JSON.stringify({ role: "operator", csrf_token: "tok-retry" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.pathname === "/api/v1/configs/import-csv") {
          return new Response(
            JSON.stringify({
              error: {
                code: "validation_error",
                message: "CSV rejected by server",
                request_id: "req-csv-1",
              },
            }),
            { status: 422, headers: { "Content-Type": "application/json" } },
          );
        }
        if (url.pathname === "/api/v1/configs" && method === "POST") {
          configPostAttempts += 1;
          if (configPostAttempts === 1) {
            return new Response(
              JSON.stringify({
                error: {
                  code: "session_required",
                  message: "Session required",
                  request_id: "req-auth-1",
                },
              }),
              { status: 401, headers: { "Content-Type": "application/json" } },
            );
          }
          return new Response(
            JSON.stringify({ version: createdVersion, diff_from: null, diffs: [] }),
            { status: 201, headers: { "Content-Type": "application/json" } },
          );
        }
        return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );

    render(
      <Providers>
        <MemoryRouter>
          <ChargingPage />
        </MemoryRouter>
      </Providers>,
    );

    // Server-side CSV 422 error surfaces in status alert
    fireEvent.change(screen.getByLabelText("充电桩 CSV 文本"), {
      target: { value: `${CSV_HEADER}\nC01,ST01,N00,60,0,480` },
    });
    fireEvent.click(screen.getByTestId("import-csv-btn"));
    await waitFor(() =>
      expect(screen.getByText(/提交的数据未通过校验.*CSV rejected by server/)).toBeDefined(),
    );

    // Clear notes (covers empty-notes null branch) and save: first 401 -> openSession -> retry 201
    fireEvent.change(screen.getByLabelText("版本备注"), { target: { value: "   " } });
    fireEvent.click(screen.getByTestId("save-config-btn"));
    await waitFor(() => expect(screen.getByTestId("config-saved-banner")).toBeDefined());
    expect(configPostAttempts).toBe(2);
    expect(screen.getByText(/已创建首个配置版本/)).toBeDefined();
  });

  it("detects dirty fields against a loaded immutable version and renders all 4 charging zones", async () => {
    const version = {
      ...DEFAULT_CHARGING_DRAFT,
      config_version_id: "CFG-V0001-BASE01",
      kind: "objective_weights",
      version: 1,
      created_by: "operator",
      created_at: "2026-12-15T00:00:00Z",
    };
    expect(diffChargingConfigDraft(version, draftFromVersion(version))).toEqual([]);
    const modified = draftFromVersion(version);
    modified.weights = { ...modified.weights, tardiness: 25 };
    modified.chargers = modified.chargers.slice(0, 2);
    expect(diffChargingConfigDraft(version, modified)).toEqual(["充电桩", "目标权重"]);

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const raw =
          typeof input === "string"
            ? input
            : input instanceof Request
              ? input.url
              : input.toString();
        const url = new URL(raw, "http://localhost");
        if (url.pathname === "/api/v1/session") {
          return new Response(JSON.stringify({ role: "operator", csrf_token: "tok-z" }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        if (url.pathname === "/api/v1/configs") {
          return new Response(JSON.stringify([version]), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          });
        }
        return new Response("[]", { status: 200, headers: { "Content-Type": "application/json" } });
      }),
    );

    render(
      <Providers>
        <MemoryRouter>
          <ChargingPage />
        </MemoryRouter>
      </Providers>,
    );

    expect(screen.getByTestId("charging-zone-resources")).toBeDefined();
    expect(screen.getByTestId("charging-zone-tariff")).toBeDefined();
    expect(screen.getByTestId("charging-zone-weights")).toBeDefined();
    expect(screen.getByTestId("charging-zone-playground")).toBeDefined();
    expect(screen.getByTestId("config-draft-status").textContent).toContain("本地未保存草稿");

    // Load saved version -> shows synced status; mutating weight switches status to unsaved dirty fields
    const combo = screen
      .getByTestId("config-version-select")
      .querySelector("input[role='combobox']")!;
    fireEvent.mouseDown(combo);
    fireEvent.click((await screen.findAllByText(/CFG-V0001-BASE01 \(v1/)).at(-1)!);
    await waitFor(() =>
      expect(screen.getByTestId("config-draft-status").textContent).toContain("与已保存版本"),
    );
    fireEvent.click(screen.getByTestId("weight-preset-punctuality"));
    expect(screen.getByTestId("config-draft-status").textContent).toContain("目标权重");
  });
});
