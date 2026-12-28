import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { WelcomeScreen } from "@/components/WelcomeScreen";

describe("WelcomeScreen conversation preferences", () => {
  it("lets users choose first-reply preferences before selecting a starter", () => {
    const onPromptSelect = vi.fn();
    const onSupportStyleChange = vi.fn();
    const onFeelingChange = vi.fn();
    render(
      <WelcomeScreen
        onPromptSelect={onPromptSelect}
        supportStyle="balanced"
        selfReportedFeeling=""
        onSupportStyleChange={onSupportStyleChange}
        onFeelingChange={onFeelingChange}
      />,
    );

    fireEvent.change(screen.getByRole("combobox", { name: "Response style" }), {
      target: { value: "listen" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: "Optional check-in" }), {
      target: { value: "grieving" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Relationships/ }));

    expect(onSupportStyleChange).toHaveBeenCalledWith("listen");
    expect(onFeelingChange).toHaveBeenCalledWith("grieving");
    expect(onPromptSelect).toHaveBeenCalledWith(
      "Tell me something about your relationship today — what's on your mind?",
    );
    expect(screen.getByText("These choices go with your first message. A check-in is not added to Mood Tracker.")).toBeTruthy();
  });
});
