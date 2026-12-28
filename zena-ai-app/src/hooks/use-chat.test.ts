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

  it("submits only the selected feedback rating", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 200 }));
    const { result } = renderHook(() => useChat());

    await act(async () => {
      await result.current.submitFeedback("helpful");
    });

    expect(fetchMock).toHaveBeenCalledOnce();
    expect(fetchMock.mock.calls[0][0]).toBe("/api/zena-ai/feedback/");
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({ rating: "helpful" });
  });

  it("submits only a fixed feedback reason with the not-helpful rating", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(null, { status: 200 }));
    const { result } = renderHook(() => useChat());

    await act(async () => {
      await result.current.submitFeedback("not_helpful", "too_generic");
    });

    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
      rating: "not_helpful",
      reason: "too_generic",
    });
  });

  it("sends selected support style and self-reported check-in with the chat request", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response("data: [DONE]\n\n", {
        status: 200,
        headers: { "Content-Type": "text/event-stream" },
      }),
    );
    const { result } = renderHook(() => useChat());

    await act(async () => {
      await result.current.sendMessage("I want to talk.", undefined, {
        supportStyle: "listen",
        selfReportedFeeling: "grieving",
      });
    });

    const requestBody = JSON.parse(String(fetchMock.mock.calls[0][1]?.body));
    expect(requestBody.preferences).toEqual({
      support_style: "listen",
      self_reported_feeling: "grieving",
    });
    expect(requestBody.messages).toEqual([{ role: "user", content: "I want to talk." }]);
  });
});
