import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { App } from "@/app/App";

describe("App", () => {
  it("renders the application title", () => {
    render(<App />);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toContain("港区电动集卡");
  });
});
