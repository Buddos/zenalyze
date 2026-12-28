import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ChatInput } from "@/components/ChatInput";

describe("ChatInput support preferences", () => {
  it("sends a selected response style and self-reported check-in with the message", () => {
    const onSend = vi.fn();
    render(<ChatInput onSend={onSend} isLoading={false} />);

    fireEvent.change(screen.getByPlaceholderText("Share what's on your mind..."), {
      target: { value: "I could use support." },
    });
    fireEvent.change(screen.getByRole("combobox", { name: /Response style for this reply/ }), {
      target: { value: "reflect" },
    });
    fireEvent.change(screen.getByRole("combobox", { name: /Optional check-in to share/ }), {
      target: { value: "grieving" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(onSend).toHaveBeenCalledWith("I could use support.", [], {
      supportStyle: "reflect",
      selfReportedFeeling: "grieving",
    });
  });
});
