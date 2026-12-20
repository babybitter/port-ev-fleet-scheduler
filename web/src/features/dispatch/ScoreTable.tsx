import { terms, type Option } from "./scores";
const names = ["延误", "排队", "能耗", "完工", "优先奖励"];
export function ScoreTable({ options, chosen = true }: { options: Option[]; chosen?: boolean }) {
  const first = options[0];
  if (!first) return null;
  const second = options[1];
  const parts = terms(first);
  const delta = second ? terms(second).map((v, i) => v - parts[i]!) : [];
  const best = Math.max(...delta);
  return (
    <div
      style={{
        background: "#f1faf8",
        borderRadius: 8,
        padding: 12,
        fontSize: 13,
        overflowX: "auto",
        color: "#144652",
      }}
    >
      <strong>可行方案评分 · J 越低越优</strong> 先校验电量与充电可用性，再比较各项加权贡献。
      <br />
      <div style={{ marginBlock: 8 }}>
        P{first.priority} J = {first.priority === 1 ? 4 : first.priority === 2 ? 2 : 1} ×{" "}
        {first.late.toFixed(2)} 分钟 + 0.55 × {first.wait.toFixed(2)} 分钟 + 0.04 ×{" "}
        {first.energy.toFixed(2)} kWh + 0.005 × {first.finish.toFixed(2)} 分钟 −{" "}
        {3 - first.priority} ≈ <b>{first.score.toFixed(3)}</b>
      </div>
      <table
        style={{
          width: "100%",
          textAlign: "right",
          whiteSpace: "nowrap",
          borderSpacing: "10px 5px",
          fontVariantNumeric: "tabular-nums",
        }}
      >
        <thead>
          <tr>
            <th>车辆 / 任务 / 充电</th>
            {names.map((n) => (
              <th key={n}>{n}</th>
            ))}
            <th>总分 J</th>
            <th>与首行差</th>
          </tr>
        </thead>
        <tbody>
          {options.map((o, i) => (
            <tr key={i} style={{ background: i ? "white" : "#ccf1e6" }}>
              <td>
                {!i && chosen ? "✓ 已选 " : ""}
                {o.vehicle} / {o.task} / {o.charger || "直达"} · P{o.priority}
              </td>
              {terms(o).map((v, j) => (
                <td key={j}>{v.toFixed(3)}</td>
              ))}
              <td>
                <b>{o.score.toFixed(3)}</b>
              </td>
              <td>{(o.score - first.score).toFixed(3)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {second && best > 0 && (
        <>
          相较第二行，首行在「{names[delta.indexOf(best)]}」项减少 {best.toFixed(3)} 分，综合相差{" "}
          {(second.score - first.score).toFixed(3)} 分。
        </>
      )}
      {first.soc != null && <> 首行预计完工电量 {first.soc.toFixed(1)}%。</>}
    </div>
  );
}
