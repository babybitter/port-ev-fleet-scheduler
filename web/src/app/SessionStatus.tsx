import { Alert, Button, Tag } from "antd";

import { useSession } from "@/app/session";
import { ApiError, UNREACHABLE } from "@/shared/api/client";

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
    return <Tag className="session-status">正在连接 API</Tag>;
  }
  const role = session.data.role === "scenario_admin" ? "场景管理员" : "操作员";
  return (
    <Tag className="session-status" color="success">
      {role}会话
    </Tag>
  );
}

function why(error: unknown): string {
  if (error instanceof ApiError && error.code === UNREACHABLE) {
    return "连不上 API：页面可以看，改动无法提交。";
  }
  return error instanceof Error ? `会话没有打开：${error.message}` : "会话没有打开。";
}
