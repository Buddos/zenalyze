import { createEvent, fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ChatInput } from "@/components/ChatInput";

describe("ChatInput keyboard and layout", () => {
  it("keeps preference controls off the active-chat composer", () => {
    const onSend = vi.fn();
    render(<ChatInput onSend={onSend} isLoading={false} conversationStarted={false} />);
    const textarea = screen.getByPlaceholderText("Share what's on your mind...");

    expect(textarea.className).toContain("chat-message-input");
    fireEvent.change(textarea, { target: { value: "I could use support." } });
    expect(screen.queryAllByRole("combobox")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(onSend).toHaveBeenCalledWith("I could use support.", []);
  });

  it("sends with Enter and reserves Shift+Enter for a new line", () => {
    const onSend = vi.fn();
    render(<ChatInput onSend={onSend} isLoading={false} conversationStarted={false} />);
    const textarea = screen.getByPlaceholderText("Share what's on your mind...");

    fireEvent.change(textarea, { target: { value: "Hello Zena" } });
    const shiftEnter = createEvent.keyDown(textarea, { key: "Enter", shiftKey: true });
    fireEvent(textarea, shiftEnter);
    expect(shiftEnter.defaultPrevented).toBe(false);
    expect(onSend).not.toHaveBeenCalled();

    const enter = createEvent.keyDown(textarea, { key: "Enter", shiftKey: false });
    fireEvent(textarea, enter);

    expect(enter.defaultPrevented).toBe(true);
    expect(onSend).toHaveBeenCalledWith("Hello Zena", []);
    expect(screen.getByText("Enter to send · Shift+Enter for a new line")).toBeTruthy();
  });

  it("uses Enter for a new line in an active conversation and submits with Send", () => {
    const onSend = vi.fn();
    render(<ChatInput onSend={onSend} isLoading={false} conversationStarted />);
    const textarea = screen.getByPlaceholderText("Share what's on your mind...");

    fireEvent.change(textarea, { target: { value: "A follow-up message." } });
    const enter = createEvent.keyDown(textarea, { key: "Enter", shiftKey: false });
    fireEvent(textarea, enter);

    expect(enter.defaultPrevented).toBe(false);
    expect(onSend).not.toHaveBeenCalled();
    expect(screen.getByText("Enter for a new line · Use Send to submit")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Send message" }));

    expect(onSend).toHaveBeenCalledWith("A follow-up message.", []);
  });

  it("does not submit while an input method is composing text", () => {
    const onSend = vi.fn();
    render(<ChatInput onSend={onSend} isLoading={false} conversationStarted={false} />);
    const textarea = screen.getByPlaceholderText("Share what's on your mind...");
    fireEvent.change(textarea, { target: { value: "Composing text" } });

    fireEvent.keyDown(textarea, {
      key: "Enter",
      shiftKey: false,
      isComposing: true,
    });

    expect(onSend).not.toHaveBeenCalled();
  });
});
