import type { ReactNode } from "react";

import { Typography } from "antd";

import { usePageTitle } from "@/shared/usePageTitle";

type Props = {
  /** What the page is called, in the menu and in the tab. */
  title: string;
  /** What the page will hold, in one sentence. */
  coming: ReactNode;
};

/** A page of the application that is not built yet: its name, and what is to come. */
export function PagePlaceholder({ title, coming }: Props) {
  usePageTitle(title);
  return (
    <section className="page" aria-labelledby="page-title">
      <Typography.Title id="page-title" level={2}>
        {title}
      </Typography.Title>
      <Typography.Paragraph type="secondary">{coming}</Typography.Paragraph>
      <Typography.Text type="secondary">这一页还在建设中。</Typography.Text>
    </section>
  );
}
