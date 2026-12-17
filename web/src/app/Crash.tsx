import type { ReactNode } from "react";
import { Link } from "react-router";
import { Button, Result } from "antd";

type Props = {
  error: unknown;
  /** To show the part that failed again; absent when only a new page can help. */
  onRetry?: () => void;
  /** Where else to go from here. */
  back?: ReactNode;
};

/** What is shown where something failed to render. */
export function Crash({ error, onRetry, back }: Props) {
  const message = error instanceof Error && error.message.trim() ? error.message : String(error);
  return (
    <Result
      className="crash"
      status="error"
      title="这一部分没能显示出来"
      subTitle={
        <>
          <div>页面加载或渲染时出现异常，请重试或重新加载页面。</div>
          <div>{message}</div>
        </>
      }
      extra={[
        onRetry ? (
          <Button key="retry" type="primary" onClick={onRetry}>
            重试
          </Button>
        ) : null,
        back,
        <Button key="reload" onClick={() => window.location.reload()}>
          重新加载页面
        </Button>,
      ]}
    />
  );
}

/** The way back to where the application starts. */
export function BackToStart() {
  return (
    <Link to="/">
      <Button>回到调度台</Button>
    </Link>
  );
}
