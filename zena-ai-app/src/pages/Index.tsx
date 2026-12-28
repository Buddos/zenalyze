import { useRef, useEffect, useState } from "react";
import { useChat } from "@/hooks/use-chat";
import { useSpeech } from "@/hooks/use-speech";
import { ChatBubble } from "@/components/ChatBubble";
import { ChatInput } from "@/components/ChatInput";
import { WelcomeScreen } from "@/components/WelcomeScreen";
import { TypingIndicator } from "@/components/TypingIndicator";
import { Moon, RotateCcw, Sun } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useZenaTheme } from "@/hooks/use-zena-theme";
import {
  ChatOptions,
  FeedbackReason,
  SelfReportedFeeling,
  SupportStyle,
} from "@/lib/chat-types";

const zenaAvatar = `${import.meta.env.BASE_URL}favicon.png`;

const Index = () => {
  const speech = useSpeech();
  const { isDark, toggleTheme } = useZenaTheme();
  const { messages, isLoading, sendMessage, clearMessages, submitFeedback } = useChat();
  const scrollRef = useRef<HTMLDivElement>(null);
  const [supportStyle, setSupportStyle] = useState<SupportStyle>("balanced");
  const [selfReportedFeeling, setSelfReportedFeeling] = useState<SelfReportedFeeling | "">("");

  useEffect(() => {
    if (scrollRef.current) {
      scrollRef.current.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" });
    }
  }, [messages, isLoading]);

  const hasMessages = messages.length > 0;

  const handleSend = (text: string, images?: string[]) => {
    speech.stopSpeaking();
    const firstReplyOptions: ChatOptions = {
      supportStyle,
      ...(selfReportedFeeling ? { selfReportedFeeling } : {}),
    };
    sendMessage(text, images, hasMessages ? undefined : firstReplyOptions);
  };

  const handleFeedbackAdjustment = (reason: FeedbackReason) => {
    speech.stopSpeaking();
    sendMessage(
      "Please try again, taking my feedback into account.",
      undefined,
      { responseAdjustment: reason },
    );
  };

  return (
    <div className="flex flex-col h-screen max-h-screen bg-background">
      <header className="flex items-center justify-between px-5 py-3 border-b border-border bg-background/80 backdrop-blur-sm">
        <div className="flex items-center gap-3">
          <img
            src={zenaAvatar}
            alt="Zena AI"
            className="w-9 h-9 rounded-xl object-cover"
          />
          <div>
            <h2 className="font-display text-lg font-semibold text-foreground leading-tight">Zena AI</h2>
            <p className="text-xs text-muted-foreground">Your daily wellbeing companion</p>
          </div>
        </div>
        <div className="flex items-center gap-1">
          <Button
            type="button"
            variant="ghost"
            size="icon"
            onClick={toggleTheme}
            aria-label={`Switch to ${isDark ? "light" : "dark"} mode`}
            title={`Switch to ${isDark ? "light" : "dark"} mode`}
            className="text-muted-foreground hover:text-foreground"
          >
            {isDark ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
          </Button>
          {hasMessages && (
            <Button
              variant="ghost"
              size="sm"
              onClick={() => {
                speech.stopSpeaking();
                clearMessages();
                setSupportStyle("balanced");
                setSelfReportedFeeling("");
              }}
              className="text-muted-foreground hover:text-foreground"
            >
              <RotateCcw className="w-4 h-4 mr-1" />
              New chat
            </Button>
          )}
        </div>
      </header>

      <div ref={scrollRef} className="flex-1 overflow-y-auto">
        {!hasMessages ? (
          <WelcomeScreen
            onPromptSelect={handleSend}
            supportStyle={supportStyle}
            selfReportedFeeling={selfReportedFeeling}
            onSupportStyleChange={setSupportStyle}
            onFeelingChange={setSelfReportedFeeling}
          />
        ) : (
          <div className="max-w-2xl mx-auto px-4 py-6 space-y-4">
            {messages.map((msg) => (
              <ChatBubble
                key={msg.id}
                message={msg}
                isReading={speech.speakingId === msg.id}
                onRead={(text, id) => speech.speak(text, id)}
                onStopReading={speech.stopSpeaking}
                canSpeak={speech.supported}
                canRate={!isLoading}
                onFeedback={submitFeedback}
                onAdjust={handleFeedbackAdjustment}
              />
            ))}
            {isLoading && messages[messages.length - 1]?.role === "user" && <TypingIndicator />}
          </div>
        )}
      </div>

      <div className="max-w-2xl mx-auto w-full">
        <ChatInput
          onSend={handleSend}
          isLoading={isLoading}
          conversationStarted={hasMessages}
        />
      </div>
    </div>
  );
};

export default Index;
