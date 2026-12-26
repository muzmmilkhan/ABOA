import { render, screen } from "@testing-library/react";
import { App } from "./App";

test("renders the control center shell with navigation", () => {
  render(<App />);
  expect(screen.getByRole("heading", { name: "Operations Control Center" })).toBeInTheDocument();
  expect(screen.getByRole("navigation", { name: "Main" })).toHaveTextContent("Approvals");
});
