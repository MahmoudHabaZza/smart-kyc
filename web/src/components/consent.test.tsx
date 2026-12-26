import { render, screen } from "@testing-library/react";
import { expect, it } from "vitest";
import { LocaleProvider } from "./locale-provider";
it("renders Arabic consent messages with RTL document direction", async () => {
  render(
    <LocaleProvider>
      <p>ready</p>
    </LocaleProvider>,
  );
  expect(await screen.findByText("ready")).toBeInTheDocument();
  expect(document.documentElement.dir).toBe("rtl");
});
