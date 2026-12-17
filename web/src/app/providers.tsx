import { useState, type ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { App as AntApp, ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";

function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // One more try covers a connection that hiccuped; after that a person decides.
        retry: 1,
        refetchOnWindowFocus: false,
      },
    },
  });
}

const THEME_CONFIG = {
  token: {
    colorPrimary: "#087F78",
    colorInfo: "#0284C7",
    colorSuccess: "#16A34A",
    colorWarning: "#D97706",
    colorError: "#DC2626",
    colorBgLayout: "#F3F6F8",
    colorBgContainer: "#FFFFFF",
    colorBorderSecondary: "#E2E8F0",
    borderRadius: 8,
    fontSize: 14,
  },
  components: {
    Layout: {
      siderBg: "#10232E",
      headerBg: "#FFFFFF",
      bodyBg: "#F3F6F8",
    },
    Menu: {
      darkItemBg: "#10232E",
      darkSubMenuItemBg: "#0B1922",
      darkItemSelectedBg: "#087F78",
      darkItemColor: "#CBD5E1",
      darkItemSelectedColor: "#FFFFFF",
      darkItemHoverColor: "#FFFFFF",
      darkItemHoverBg: "rgba(255, 255, 255, 0.08)",
    },
    Card: {
      borderRadiusLG: 8,
    },
    Table: {
      cellFontSizeSM: 13,
    },
  },
};

/** What the pages are shown inside: the cache of the server's data, and the language and theme of the components. */
export function Providers({ children }: { children: ReactNode }) {
  const [queryClient] = useState(createQueryClient);
  return (
    <QueryClientProvider client={queryClient}>
      <ConfigProvider locale={zhCN} theme={THEME_CONFIG}>
        <AntApp>{children}</AntApp>
      </ConfigProvider>
    </QueryClientProvider>
  );
}
