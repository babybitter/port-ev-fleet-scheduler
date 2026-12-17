import { describe, expect, it } from "vitest";

import { ApiError, NOT_OF_THE_CONTRACT, UNREACHABLE } from "@/shared/api/client";

import {
  chargingAlgoLabel,
  configDiffFieldLabel,
  disturbanceUnitLabel,
  formatUserError,
  jobStatusLabel,
  loadRegimeLabel,
  policyLabel,
  rejectionReasonLabel,
  runStatusLabel,
} from "./labels";

describe("shared plain-language labels and user-facing error formatting", () => {
  it("maps canonical domain codes to consistent Chinese labels with safe fallbacks", () => {
    expect(loadRegimeLabel("normal")).toBe("常规负荷");
    expect(loadRegimeLabel("peak")).toBe("高峰负荷");
    expect(loadRegimeLabel("stress")).toBe("压力负荷");
    expect(loadRegimeLabel("custom")).toBe("custom");

    expect(runStatusLabel("finished")).toBe("已完成");
    expect(runStatusLabel("unknown")).toBe("unknown");

    expect(jobStatusLabel("completed")).toBe("已完成");
    expect(jobStatusLabel("failed")).toBe("执行失败");
    expect(jobStatusLabel("other")).toBe("other");

    expect(policyLabel("fcfs_baseline")).toBe("先到先服务（基础对照）");
    expect(policyLabel("rolling_heuristic")).toBe("20 分钟滚动启发式");
    expect(policyLabel("custom_policy")).toBe("custom_policy");

    expect(chargingAlgoLabel("auto")).toBe("自动择优（多算法接力）");
    expect(chargingAlgoLabel("custom_algo")).toBe("custom_algo");

    expect(configDiffFieldLabel("chargers")).toBe("充电桩清单");
    expect(configDiffFieldLabel("custom_field")).toBe("custom_field");

    expect(disturbanceUnitLabel("charger_count")).toBe("台充电桩");
    expect(disturbanceUnitLabel("custom_unit")).toBe("custom_unit");

    expect(rejectionReasonLabel("no_capacity")).toBe("充电桩时段或站点功率余量不足");
    expect(rejectionReasonLabel("custom_reason")).toBe("custom_reason");
  });

  it("translates technical API and network failures into actionable Chinese guidance", () => {
    expect(formatUserError(new ApiError(0, UNREACHABLE, "The API cannot be reached."))).toContain(
      "暂时无法连接后台服务",
    );
    expect(formatUserError(new ApiError(401, "session_required", "Session required"))).toContain(
      "当前操作会话已失效",
    );
    expect(formatUserError(new ApiError(429, "rate_limited", "Too many requests"))).toContain(
      "当前请求过于频繁",
    );
    expect(
      formatUserError(
        new ApiError(500, "internal_error", "Internal error", { requestId: "req-500" }),
      ),
    ).toContain("req-500");
    expect(formatUserError(new ApiError(502, NOT_OF_THE_CONTRACT, "Bad gateway"))).toContain(
      "后台服务暂时无法完成操作",
    );
    expect(
      formatUserError(
        new ApiError(422, "validation_error", "Invalid", {
          details: [{ field: "power_kw", message: "must be > 0" }],
        }),
      ),
    ).toContain("must be > 0");
    expect(formatUserError(new ApiError(409, "conflict", "Stale revision"))).toContain(
      "操作发生状态冲突",
    );
    expect(formatUserError(new ApiError(404, "not_found", "No scenario S999"))).toContain(
      "未找到对应的场景、运行或配置记录",
    );
    expect(formatUserError(new ApiError(400, "bad_request", "Bad payload"))).toBe("Bad payload");
    expect(formatUserError(new Error("自定义错误"))).toBe("自定义错误");
    expect(formatUserError("unknown")).toBe("操作未能完成，请稍后重试。");
  });
});
