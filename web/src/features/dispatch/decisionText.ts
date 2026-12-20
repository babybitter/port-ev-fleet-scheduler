const algorithms: Record<string, string> = {
  heuristic: "启发式",
  heuristic_fallback: "启发式回退",
  milp_pulp: "混合整数规划",
  cpsat: "约束规划",
  rl_policy: "强化学习",
  mappo: "多智能体近端策略优化",
  optimal: "最优解",
  feasible: "可行解",
  fallback: "回退方案",
  cpsat_fallback: "约束规划回退",
  cpsat_empty_fallback: "约束规划未选出方案，已回退",
  cpsat_preview_guard: "约束规划预检未通过，已回退",
};

function route(how: string) {
  if (how === "straight" || how === "direct") return "直接执行";
  return (
    how
      .replace(/^(?:by way of|via) charger /, "先前往充电桩 ")
      .replace(" (fast safe)", "（安全快充）") + " 补电后执行"
  );
}

function timing(when: string) {
  return when === "on time" ? "准时" : when.replace(/^late by (.+) min(?:utes)?$/, "延误 $1 分钟");
}

export function decisionText(text: string): string {
  if (!text) return "暂无说明";
  const fallback = text.match(/^\[(cpsat_\w+)\] (.+)$/);
  if (fallback?.[1] && fallback[2])
    return `${algorithms[fallback[1]] ?? fallback[1]}。${decisionText(fallback[2])}`;
  const roll = text.match(
    /^(\S+) takes (\S+) (.+): score ([^,]+), the lowest of the (\d+) ways that can be done over the (\d+) tasks within twenty minutes; it finishes at (\S+) minutes, (.+)$/,
  );
  if (roll) {
    const [, car, task, how, score, count, tasks, finish, when] = roll;
    return `车辆 ${car} ${route(how!)}任务 ${task}。20 分钟窗口内共 ${tasks} 项任务、${count} 个可行方案，本方案评分最低（${score}）。预计第 ${finish} 分钟完成，${timing(when!)}。`;
  }
  const fcfs = text.match(
    /^(\S+) has the earliest finish of the (\d+) ways that can do (\S+): (\S+) minutes, (.+)$/,
  );
  if (fcfs) {
    const [, car, count, task, finish, how] = fcfs;
    return `车辆 ${car} ${route(how!)}任务 ${task}。预计第 ${finish} 分钟完成，在 ${count} 个可行方案中最早。`;
  }
  const joint = text.match(/^(\S+) takes (\S+) (.+) \[([^\]]+)\]: (.+)$/);
  if (joint) {
    const [, car, task, how, method, detail] = joint;
    const solver = method!
      .split(":")
      .map((x) => algorithms[x] ?? x)
      .join(" · ");
    const desc = detail!
      .replace(
        /finish (\S+) min \(([^)]+)\), /,
        (_, t, w) => `预计第 ${t} 分钟完成，${timing(w)}，`,
      )
      .replace("joint score ", "联合评分 ")
      .replace(/joint batch (\d+)\/(\d+) tasks/, "联合调度选中 $1 / $2 项任务")
      .replace(
        /logit (\S+), finish (\S+) min, infer (\S+) ms/,
        "策略输出值 $1，预计第 $2 分钟完成，推理用时 $3 毫秒",
      );
    return `车辆 ${car} ${route(how!)}任务 ${task}（${solver}）。${desc}。`;
  }
  return text
    .replace(/^no_feasible_vehicle$/, "无可用车辆满足约束")
    .replace(
      /^no vehicle can do (\S+): (\d+) ways looked at, and none can$/,
      "任务 $1 的 $2 个候选方案均不可行",
    )
    .replace(
      /^no vehicle can do any of the (\d+) tasks in the window: (\d+) ways looked at for (\S+) alone, and none can$/,
      "窗口内 $1 项任务均无可行车辆，其中任务 $3 的 $2 个方案均不可行",
    )
    .replace(
      "rl_policy safety shield found no feasible vehicle for waiting tasks",
      "强化学习安全检查未找到满足待派任务约束的车辆",
    )
    .replace(
      /^(joint_rolling|cpsat_rolling) found no feasible vehicle across (\d+) waiting tasks/,
      "共 $2 项待派任务，均无可行车辆",
    )
    .replace(/\((\d+) refused candidates for (\S+)\)/, "（任务 $2 的 $1 个方案不可行）")
    .replace(
      /^vehicle (\S+) would (finish task|reach charger) (\S+) with (\S+) in its battery, below its reserve of (\S+)$/,
      (_, v, act, id, soc, min) =>
        `车辆 ${v} ${act === "finish task" ? "完成任务" : "到达充电桩"} ${id} 时预计剩余电量 ${soc}，低于安全余量 ${min}`,
    )
    .replace(
      /^vehicle (\S+) would reach charger (\S+) with (\S+) in its battery, which is the (\S+) it is asked to charge to, or more$/,
      "车辆 $1 到达充电桩 $2 时电量为 $3，已达到目标电量 $4",
    )
    .replace(
      /^charger (\S+) has no free stretch of (\S+) minutes for vehicle (\S+) from (\S+) on, before it is there until (\S+)$/,
      "充电桩 $1 在第 $4 至 $5 分钟内无法为车辆 $3 提供连续 $2 分钟的空闲时段",
    )
    .replace(/^vehicle (\S+) is unavailable until (\S+)$/, "车辆 $1 在第 $2 分钟前不可用")
    .replace(
      /^charger (\S+) status is stale and cannot be reserved$/,
      "充电桩 $1 状态已过期，无法预约",
    )
    .replace(
      /^vehicle (\S+) is quarantined for data quality \(.+\)$/,
      "车辆 $1 因数据质量问题被隔离",
    )
    .replace(
      /^vehicle (\S+) is asked to charge to (\S+) kilowatt hours, and its battery holds (\S+)$/,
      "车辆 $1 的充电目标 $2 千瓦时超过电池容量 $3 千瓦时",
    )
    .replace(
      /^task (\S+) takes (\S+) kilowatt hours on from charger (\S+), and with the reserve of vehicle (\S+) that is more than its battery holds, (\S+)$/,
      "从充电桩 $3 出发完成任务 $1 需 $2 千瓦时，加上车辆 $4 的安全余量后超过电池容量 $5 千瓦时",
    );
}

function fields(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" ? (value as Record<string, unknown>) : {};
}

export function candidateText(c: Record<string, unknown>) {
  const a = fields(c.action ?? c),
    o = fields(c.outcome);
  const details: string[] = [];
  if (a.vehicle_id) details.push(`车辆 ${a.vehicle_id}`);
  if (a.task_id) details.push(`任务 ${a.task_id}`);
  if (a.charger_id) details.push(`经充电桩 ${a.charger_id} 补电`);
  else if (a.kind === "assign") details.push("直接执行");
  if (typeof a.charge_to_kwh === "number") details.push(`目标电量 ${a.charge_to_kwh} 千瓦时`);
  if (typeof o.finish_min === "number") details.push(`预计第 ${o.finish_min.toFixed(2)} 分钟完成`);
  if (o.on_time === true) details.push("准时");
  else if (typeof o.tardiness_min === "number")
    details.push(`延误 ${o.tardiness_min.toFixed(2)} 分钟`);
  const reason = o.refused || a.rationale || a.reason;
  if (typeof reason === "string" && reason) details.push(decisionText(reason));
  const status: Record<string, string> = {
    selected: "已选中",
    rejected: "未采用",
    candidate: "备选方案",
    feasible: "可行备选",
    refused: "不可行",
  };
  const outcome = o.refused
    ? "不可行"
    : typeof o.finish_min === "number"
      ? "可行备选"
      : (status[String(c.outcome)] ?? "备选方案");
  return { outcome, description: details.join(" · ") };
}
