import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ChatInput } from "@/components/ChatInput";

describe("ChatInput support preferences", () => {
  it("keeps preference controls off the active-chat composer", () => {
    const onSend = vi.fn();
    render(<ChatInput onSend={onSend} isLoading={false} />);

    fireEvent.change(screen.getByPlaceholderText("Share what's on your mind..."), {
      target: { value: "I could use support." },
    });
    expect(screen.queryAllByRole("combobox")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(onSend).toHaveBeenCalledWith("I could use support.", []);
  });
});
