import { act, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useChat } from "@/hooks/use-chat";

const CHAT_STORAGE_KEY = "zena-ai-chat-v1";

describe("useChat conversation persistence", () => {
  beforeEach(() => {
    sessionStorage.clear();
    document.cookie = "csrftoken=test-token; path=/";
  });

  afterEach(() => {
    document.cookie = "csrftoken=; Max-Age=0; path=/";
    vi.restoreAllMocks();
  });

  it("restores the conversation after the hook is recreated", async () => {
    vi.spyOn(globalThis, "fetch").mockRejectedValue(new Error("offline"));
    const firstRender = renderHook(() => useChat());

    await act(async () => {
      await firstRender.result.current.sendMessage("Please remember this.");
    });
    firstRender.unmount();

    const nextRender = renderHook(() => useChat());
    expect(nextRender.result.current.messages[0].content).toBe("Please remember this.");
    expect(nextRender.result.current.messages[0].timestamp).toBeInstanceOf(Date);
  });

  it("removes the saved conversation when starting a new chat", () => {
    sessionStorage.setItem(
      CHAT_STORAGE_KEY,
      JSON.stringify([{
        id: "saved-message",
        role: "user",
        content: "Old chat",
        timestamp: new Date().toISOString(),
      }]),
    );
    const { result } = renderHook(() => useChat());

    act(() => result.current.clearMessages());

    expect(sessionStorage.getItem(CHAT_STORAGE_KEY)).toBeNull();
  });
});
