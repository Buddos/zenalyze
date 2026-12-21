import { useCallback, useRef, useState } from "react";
import { streamSpeech } from "@/lib/stream-speech";
import { toast } from "@/hooks/use-toast";

// Voice reply: reads a message aloud using the server text-to-speech engine.
// Tapping the same message again stops the reading. Nothing autoplays.
const TTS_URL = "/api/zena-ai/tts/";

export function useSpeech() {
  const [isSpeaking, setIsSpeaking] = useState(false);
  const [speakingId, setSpeakingId] = useState<string | null>(null);
  const speakingIdRef = useRef<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const clean = (text: string) =>
    text
      .replace(/```[\s\S]*?```/g, "")
      .replace(/[*_`#>~]/g, "")
      .replace(/\[(.*?)\]\(.*?\)/g, "$1")
      .replace(/\s+/g, " ")
      .trim();

  const stopSpeaking = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    speakingIdRef.current = null;
    setSpeakingId(null);
    setIsSpeaking(false);
  }, []);

  const speak = useCallback(
    (text: string, id?: string, onEnd?: () => void) => {
      // Tapping the same message again stops the reading
      if (id && speakingIdRef.current === id) {
        stopSpeaking();
        return;
      }
      stopSpeaking();
      const body = clean(text);
      if (!body) {
        onEnd?.();
        return;
      }
      const controller = new AbortController();
      abortRef.current = controller;
      speakingIdRef.current = id ?? null;
      setSpeakingId(id ?? null);
      setIsSpeaking(true);
      streamSpeech(TTS_URL, body, controller.signal)
        .then(() => {
          if (speakingIdRef.current === (id ?? null)) {
            speakingIdRef.current = null;
            setSpeakingId(null);
            setIsSpeaking(false);
          }
          onEnd?.();
        })
        .catch((err) => {
          if (controller.signal.aborted) return; // user tapped stop
          speakingIdRef.current = null;
          setSpeakingId(null);
          setIsSpeaking(false);
          console.error("Read-aloud failed:", err);
          toast({
            title: "Couldn't play voice",
            description: "Reading aloud isn't available right now. Please try again.",
            variant: "destructive",
          });
        });
    },
    [stopSpeaking]
  );

  return {
    isSpeaking,
    speakingId,
    speak,
    stopSpeaking,
    supported: true,
  };
}
