import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { IconButton } from "./IconButton";

describe("IconButton", () => {
  it("is named for screen readers and shows its name on hover", () => {
    const onClick = vi.fn();
    render(<IconButton icon="pause" label="Pause" onClick={onClick} />);
    const button = screen.getByRole("button", { name: "Pause" });
    expect(screen.queryByRole("tooltip")).toBeNull();

    fireEvent.mouseEnter(button);
    expect(screen.getByRole("tooltip")).toHaveTextContent("Pause");

    fireEvent.mouseLeave(button);
    expect(screen.queryByRole("tooltip")).toBeNull();
  });

  it("hides the tip when clicked or on Escape", () => {
    const onClick = vi.fn();
    render(<IconButton icon="stop" label="Stop" onClick={onClick} />);
    const button = screen.getByRole("button", { name: "Stop" });

    fireEvent.mouseEnter(button);
    fireEvent.keyDown(button, { key: "Escape" });
    expect(screen.queryByRole("tooltip")).toBeNull();

    fireEvent.mouseEnter(button);
    fireEvent.click(button);
    expect(onClick).toHaveBeenCalledOnce();
    expect(screen.queryByRole("tooltip")).toBeNull();
  });
});
