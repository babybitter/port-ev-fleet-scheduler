import { Link, useLocation } from "react-router";
import { Button, Result } from "antd";

import { usePageTitle } from "@/shared/usePageTitle";

/** What is shown at an address that is no page of the application. */
export function NotFoundPage() {
  usePageTitle("页面不存在");
  const { pathname } = useLocation();
  return (
    <Result
      status="404"
      title="页面不存在"
      subTitle={`未找到地址 ${pathname} 对应的页面，请检查链接或返回调度台。`}
      extra={
        <Link to="/">
          <Button type="primary">回到调度台</Button>
        </Link>
      }
    />
  );
}
