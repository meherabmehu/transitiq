import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it } from "vitest";
import { Disclosure, ProvenanceTag, Segmented } from "./ui";

function Picker() {
  const [v, setV] = useState<"a" | "b">("a");
  return (
    <Segmented
      label="Preference"
      value={v}
      onChange={setV}
      options={[
        { value: "a", label: "Fastest" },
        { value: "b", label: "Balanced" },
      ]}
    />
  );
}

describe("shared UI", () => {
  it("segmented control is an accessible radio group", async () => {
    render(<Picker />);
    const group = screen.getByRole("radiogroup", { name: "Preference" });
    expect(group).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: "Fastest" })).toHaveAttribute("aria-checked", "true");
    await userEvent.click(screen.getByRole("radio", { name: "Balanced" }));
    expect(screen.getByRole("radio", { name: "Balanced" })).toHaveAttribute("aria-checked", "true");
    expect(screen.getByRole("radio", { name: "Fastest" })).toHaveAttribute("aria-checked", "false");
  });

  it("labels synthetic data so it is never mistaken for measurements", () => {
    render(<ProvenanceTag kind="synthetic" />);
    expect(screen.getByText(/synthetic/i)).toBeInTheDocument();
  });

  it("disclosure hides detail until asked", async () => {
    render(<Disclosure summary="Details">Hidden text</Disclosure>);
    const toggle = screen.getByText("Details");
    await userEvent.click(toggle);
    expect(screen.getByText("Hidden text")).toBeVisible();
  });
});
