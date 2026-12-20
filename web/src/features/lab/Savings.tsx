import { useState } from "react";
import { describeCost, estimate, experiment, fields, type CostInputs } from "./economics";

export function ExperimentRecord() {
  return (
    <article className="record">
      <h3>实际节费实验结论</h3>
      <p>
        {experiment.source}。{experiment.version ?? "实验版本待同步"} ·{" "}
        {experiment.conditions ?? "实验条件待同步"}
      </p>
      <div className="exLine">
        <b>电费 · {describeCost(experiment.electricity)}</b>
        <b>综合成本 · {describeCost(experiment.total)}</b>
      </div>
      <details>
        <summary>查看待同步字段</summary>
        <ul>
          {experiment.missing.map((k) => (
            <li key={k}>{k}</li>
          ))}
        </ul>
      </details>
    </article>
  );
}
export function Savings({ a, b, minute }: { a: CostInputs; b: CostInputs; minute: number }) {
  const defaults = () => (experiment.parameters ?? [0.8, 60, 2, 300, 0.55, 0]).map(String);
  const [values, set] = useState(defaults);
  const [editing, edit] = useState(false);
  const result = estimate(a, b, values, minute);
  return (
    <section className="savings">
      <ExperimentRecord />
      {editing ? (
        <>
          <h3>调参测算 · 当前班次</h3>
          <p>
            以已完成任务含关联空驶的耗电量乘平均电价作电费估算，另加等桩车时和逾期分钟的费用。购电量与班次耗电量可能不同。初始参数仅用于测算。
          </p>
          <div className="parameters">
            {fields.map(([name, min, max], i) => (
              <label key={name}>
                {name}
                <input
                  type="number"
                  min={min}
                  max={max}
                  step={min === 1 ? 1 : "any"}
                  value={values[i]}
                  onChange={(e) => set(values.map((v, j) => (i === j ? e.target.value : v)))}
                />
              </label>
            ))}
          </div>
          {result.total ? (
            <div aria-live="polite">
              <p>估算电费 · {describeCost(result.electricity)}</p>
              <p>
                综合成本 {result.total.baseline.toFixed(2)} → {result.total.candidate.toFixed(2)} 元
                · {describeCost(result.total)}
              </p>
              <h4>年度外推 · 假设各班相同，超出实验范围</h4>
              <p>
                年综合节省 {result.annual.toFixed(2)} 元 · 年减排 {result.emissions.toFixed(2)} kg
                CO₂（负值表示增加）
              </p>
            </div>
          ) : (
            <p role="status">{result.error}</p>
          )}
          <button
            onClick={() => {
              set(defaults());
              edit(false);
            }}
          >
            恢复实验记录
          </button>
        </>
      ) : (
        <button onClick={() => edit(true)}>调整参数测算</button>
      )}
    </section>
  );
}
