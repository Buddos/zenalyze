import { useState, useCallback, useRef, useEffect } from "react";
import {
  ChatOptions,
  FeedbackRating,
  FeedbackReason,
  Message,
  SelfReportedFeeling,
  SupportStyle,
} from "@/lib/chat-types";
import { getCsrfToken } from "@/lib/csrf";
import { toast } from "@/hooks/use-toast";

const CHAT_URL = "/api/zena-ai/chat/";
const CSRF_URL = "/api/zena-ai/csrf/";
const FEEDBACK_URL = "/api/zena-ai/feedback/";
const CHAT_STORAGE_KEY = "zena-ai-chat-v1";

function readSavedMessages(): Message[] {
  try {
    const saved = sessionStorage.getItem(CHAT_STORAGE_KEY);
    if (!saved) return [];

    const parsed: unknown = JSON.parse(saved);
    if (!Array.isArray(parsed)) return [];

    return parsed.flatMap((value): Message[] => {
      if (typeof value !== "object" || value === null) return [];
      const message = value as Record<string, unknown>;
      if (
        typeof message.id !== "string" ||
        (message.role !== "user" && message.role !== "assistant") ||
        typeof message.content !== "string" ||
        typeof message.timestamp !== "string"
      ) {
        return [];
      }

      const timestamp = new Date(message.timestamp);
      if (Number.isNaN(timestamp.getTime())) return [];

      return [{
        id: message.id,
        role: message.role,
        content: message.content,
        timestamp,
        images: Array.isArray(message.images)
          ? message.images.filter((image): image is string => typeof image === "string")
          : undefined,
        supportStyle: getSupportStyle(message.supportStyle),
        selfReportedFeeling: getSelfReportedFeeling(message.selfReportedFeeling),
      }];
    });
  } catch (error) {
    console.error("Could not restore the saved Zena AI conversation.", error);
    return [];
  }
}

type ApiContent =
  | string
  | Array<
      | { type: "text"; text: string }
      | { type: "image_url"; image_url: { url: string } }
    >;

type ChatStreamChunk = {
  error?: string;
  choices?: Array<{ delta?: { content?: string } }>;
};

function getSupportStyle(value: unknown): SupportStyle | undefined {
  switch (value) {
    case "balanced":
    case "listen":
    case "reflect":
    case "next_step":
      return value;
    default:
      return undefined;
  }
}

function getSelfReportedFeeling(value: unknown): SelfReportedFeeling | undefined {
  switch (value) {
    case "low":
    case "anxious":
    case "overwhelmed":
    case "grieving":
    case "okay":
    case "hopeful":
      return value;
    default:
      return undefined;
  }
}

async function getOrCreateCsrfToken(signal: AbortSignal) {
  let token = getCsrfToken();
  if (!token) {
    const response = await fetch(CSRF_URL, {
      credentials: "same-origin",
      signal,
    });
    if (!response.ok) {
      throw new Error(`Could not initialize a secure chat session (HTTP ${response.status}).`);
    }
    token = getCsrfToken();
  }
  if (!token) {
    throw new Error("A secure session token is missing. Refresh the page and sign in again.");
  }
  return token;
}

export function useChat(onAssistantDone?: (text: string) => void) {
  const [messages, setMessages] = useState<Message[]>(readSavedMessages);
  const [isLoading, setIsLoading] = useState(false);
  const abortRef = useRef<AbortController | null>(null);
  const persistenceErrorRef = useRef(false);

  const submitFeedback = useCallback(async (rating: FeedbackRating, reason?: FeedbackReason) => {
    const controller = new AbortController();
    const csrfToken = await getOrCreateCsrfToken(controller.signal);
    const response = await fetch(FEEDBACK_URL, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": csrfToken,
      },
      body: JSON.stringify({ rating, ...(reason ? { reason } : {}) }),
      credentials: "same-origin",
      signal: controller.signal,
    });

    if (!response.ok) {
      const errorData = await response.json().catch(() => ({}));
      throw new Error(errorData.error || "Could not record your feedback.");
    }
  }, []);

  useEffect(() => {
    try {
      if (messages.length) {
        sessionStorage.setItem(CHAT_STORAGE_KEY, JSON.stringify(messages));
      } else {
        sessionStorage.removeItem(CHAT_STORAGE_KEY);
      }
      persistenceErrorRef.current = false;
    } catch (error) {
      console.error("Could not save the Zena AI conversation for this tab.", error);
      if (!persistenceErrorRef.current) {
        toast({
          title: "Chat couldn't be saved",
          description: "This conversation may not be restored if the page reloads.",
          variant: "destructive",
        });
        persistenceErrorRef.current = true;
      }
    }
  }, [messages]);

  const sendMessage = useCallback(
    async (input: string, images?: string[], options?: ChatOptions) => {
      const userMsg: Message = {
        id: crypto.randomUUID(),
        role: "user",
        content: input,
        timestamp: new Date(),
        images: images && images.length ? images : undefined,
        supportStyle: options?.supportStyle === "balanced" ? undefined : options?.supportStyle,
        selfReportedFeeling: options?.selfReportedFeeling,
      };
      setMessages((prev) => [...prev, userMsg]);
      setIsLoading(true);

      let assistantSoFar = "";
      const assistantId = crypto.randomUUID();

      const upsert = (chunk: string) => {
        assistantSoFar += chunk;
        setMessages((prev) => {
          const last = prev[prev.length - 1];
          if (last?.role === "assistant" && last.id === assistantId) {
            return prev.map((m, i) =>
              i === prev.length - 1 ? { ...m, content: assistantSoFar } : m
            );
          }
          return [
            ...prev,
            {
              id: assistantId,
              role: "assistant",
              content: assistantSoFar,
              timestamp: new Date(),
            },
          ];
        });
      };

      try {
        const controller = new AbortController();
        abortRef.current = controller;
        const csrfToken = await getOrCreateCsrfToken(controller.signal);

        const allMessages = [...messages.slice(-9), userMsg].map((m) => {
          let content: ApiContent = m.content;
          if (m.role === "user" && m.images && m.images.length) {
            content = [
              { type: "text", text: m.content || "(image attached)" },
              ...m.images.map((url) => ({
                type: "image_url" as const,
                image_url: { url },
              })),
            ];
          }
          return { role: m.role, content };
        });

        const resp = await fetch(CHAT_URL, {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-CSRFToken": csrfToken,
          },
          body: JSON.stringify({
            messages: allMessages,
            preferences: {
              support_style: options?.supportStyle ?? "balanced",
              self_reported_feeling: options?.selfReportedFeeling,
            },
            ...(options?.responseAdjustment
              ? { response_adjustment: options.responseAdjustment }
              : {}),
          }),
          credentials: "same-origin",
          signal: controller.signal,
        });

        if (!resp.ok) {
          const errData = await resp.json().catch(() => ({}));
          throw new Error(
            errData.error || `Zena's chat service returned HTTP ${resp.status}. Check the Django connection.`
          );
        }
        if (!resp.body) {
          throw new Error("Zena's chat service returned an empty response.");
        }

        const reader = resp.body.getReader();
        const decoder = new TextDecoder();
        let buf = "";
        let done = false;

        while (!done) {
          const { done: rDone, value } = await reader.read();
          if (rDone) break;
          buf += decoder.decode(value, { stream: true });

          let idx: number;
          while ((idx = buf.indexOf("\n")) !== -1) {
            let line = buf.slice(0, idx);
            buf = buf.slice(idx + 1);
            if (line.endsWith("\r")) line = line.slice(0, -1);
            if (line.startsWith(":") || line.trim() === "") continue;
            if (!line.startsWith("data: ")) continue;
            const json = line.slice(6).trim();
            if (json === "[DONE]") {
              done = true;
              break;
            }
            let parsed: ChatStreamChunk;
            try {
              parsed = JSON.parse(json);
            } catch {
              throw new Error("The AI service returned an invalid response.");
            }
            if (typeof parsed.error === "string" && parsed.error) throw new Error(parsed.error);
            const c = parsed.choices?.[0]?.delta?.content;
            if (c) upsert(c);
          }
        }

        if (assistantSoFar && onAssistantDone) onAssistantDone(assistantSoFar);
      } catch (error: unknown) {
        if (!(error instanceof Error) || error.name !== "AbortError") {
          const message = error instanceof Error ? error.message : "Zeni is temporarily unavailable. Please try again.";
          upsert(`\n\n*${message}*`);
        }
      } finally {
        setIsLoading(false);
        abortRef.current = null;
      }
    },
    [messages, onAssistantDone]
  );

  const clearMessages = useCallback(() => setMessages([]), []);

  return { messages, isLoading, sendMessage, clearMessages, submitFeedback };
}
