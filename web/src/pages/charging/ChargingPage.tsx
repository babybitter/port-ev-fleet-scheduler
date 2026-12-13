import { PagePlaceholder } from "@/shared/components/PagePlaceholder";

/** 充电配置：站点与充电桩、电价、目标权重、求解设置。 */
export function ChargingPage() {
  return (
    <PagePlaceholder
      title="充电配置"
      coming="充电站与充电桩、电价方案、目标权重与求解设置；每次保存生成新的配置版本，试算之后再看负荷。"
    />
  );
}
