import { Alert, Button, Tag } from "antd";

import { useSession } from "@/app/session";
import { formatUserError } from "@/shared/labels";

/** Whether the page has a session with the API, and of what kind. */
export function SessionStatus() {
  const session = useSession();

  if (session.isError) {
    return (
      <Alert
        className="session-status"
        showIcon
        type="warning"
        title={why(session.error)}
        action={
          <Button size="small" onClick={() => void session.refetch()}>
            重试
          </Button>
        }
      />
    );
  }
  if (session.isPending) {
    return <Tag className="session-status">正在连接后台服务…</Tag>;
  }
  const role = session.data.role === "scenario_admin" ? "场景管理员" : "调度操作员";
  return (
    <Tag className="session-status" color="success">
      {role}会话
    </Tag>
  );
}

function why(error: unknown): string {
  return `会话未能建立：${formatUserError(error, "请点击重试以重新连接后台服务。")}`;
}
