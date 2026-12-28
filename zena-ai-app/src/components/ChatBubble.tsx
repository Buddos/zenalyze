import { useState } from "react";
import {
  FEEDBACK_REASON_OPTIONS,
  FeedbackRating,
  FeedbackReason,
  Message,
  SelfReportedFeeling,
  SupportStyle,
} from "@/lib/chat-types";
import ReactMarkdown from "react-markdown";
import { motion } from "framer-motion";
import { ThumbsDown, ThumbsUp, Volume2, Square } from "lucide-react";

interface ChatBubbleProps {
  message: Message;
  isReading: boolean;
  onRead: (text: string, id: string) => void;
  onStopReading: () => void;
  canSpeak: boolean;
  canRate: boolean;
  onFeedback: (rating: FeedbackRating, reason?: FeedbackReason) => Promise<void>;
  onAdjust: (reason: FeedbackReason) => void;
}

const zenaAvatar = `${import.meta.env.BASE_URL}favicon.png`;
const supportStyleLabels: Record<SupportStyle, string> = {
  balanced: "Balanced",
  listen: "Just listen",
  reflect: "Help me reflect",
  next_step: "One small next step",
};
const feelingLabels: Record<SelfReportedFeeling, string> = {
  low: "Feeling low",
  anxious: "Feeling anxious",
  overwhelmed: "Feeling overwhelmed",
  grieving: "Grieving a loss",
  okay: "Feeling okay",
  hopeful: "Feeling hopeful",
};

export function ChatBubble({
  message,
  isReading,
  onRead,
  onStopReading,
  canSpeak,
  canRate,
  onFeedback,
  onAdjust,
}: ChatBubbleProps) {
  const isUser = message.role === "user";
  const [feedbackState, setFeedbackState] = useState<
    "idle" | "choosing_reason" | "sending" | "sent"
  >("idle");
  const [feedbackError, setFeedbackError] = useState(false);
  const [selectedReason, setSelectedReason] = useState<FeedbackReason | "">("");
  const [sentRating, setSentRating] = useState<FeedbackRating | null>(null);

  const submitRating = async (rating: FeedbackRating, reason?: FeedbackReason) => {
    if (!canRate || (feedbackState !== "idle" && feedbackState !== "choosing_reason")) return;
    setFeedbackState("sending");
    setFeedbackError(false);
    try {
      await onFeedback(rating, reason);
      setSentRating(rating);
      setFeedbackState("sent");
    } catch (error) {
      console.error("Could not submit Zena AI feedback.", error);
      setFeedbackState(rating === "not_helpful" ? "choosing_reason" : "idle");
      setFeedbackError(true);
    }
  };

  const toggleRead = () => {
    if (isReading) {
      onStopReading();
    } else {
      onRead(message.content, message.id);
    }
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.3, ease: "easeOut" }}
      className={`flex gap-3 ${isUser ? "justify-end" : "justify-start"}`}
    >
      {!isUser && (
        <img
          src={zenaAvatar}
          alt="Zeni"
          className="w-8 h-8 rounded-full object-cover shrink-0 mt-1 shadow-sm"
        />
      )}
      <div
        className={`max-w-[80%] rounded-2xl px-4 py-3 ${
          isUser
            ? "bg-primary text-primary-foreground rounded-br-md"
            : "bg-card text-card-foreground rounded-bl-md border border-border"
        }`}
      >
        {message.images && message.images.length > 0 && (
          <div className={`grid gap-2 ${message.images.length > 1 ? "grid-cols-2" : "grid-cols-1"} ${message.content ? "mb-2" : ""}`}>
            {message.images.map((src, i) => (
              <img
                key={i}
                src={src}
                alt={`attachment ${i + 1}`}
                className="rounded-lg max-h-48 w-full object-cover"
              />
            ))}
          </div>
        )}
        {isUser ? (
          <>
            {(message.supportStyle || message.selfReportedFeeling) && (
              <p className="mb-2 text-xs opacity-80">
                Shared for this reply
                {message.supportStyle ? ` · ${supportStyleLabels[message.supportStyle]}` : ""}
                {message.selfReportedFeeling ? ` · ${feelingLabels[message.selfReportedFeeling]}` : ""}
              </p>
            )}
            {message.content && <p className="text-sm leading-relaxed whitespace-pre-wrap">{message.content}</p>}
          </>
        ) : (
          <div className="prose prose-sm max-w-none text-card-foreground dark:prose-invert prose-p:my-1 prose-ul:my-1 prose-li:my-0 prose-headings:my-2 prose-strong:text-foreground">
            <ReactMarkdown>{message.content}</ReactMarkdown>
          </div>
        )}
        {!isUser && message.content && (
          <div className="mt-3 border-t border-border/70 pt-2">
            {feedbackState === "sent" ? (
              <div className="flex flex-wrap items-center gap-2">
                <p className="text-xs text-muted-foreground mb-0">
                  Thanks. {selectedReason ? "Your rating and chosen reason are counted with others." : "Your rating is counted with others."} Chat text and images are not included.
                </p>
                {sentRating === "not_helpful" && selectedReason && (
                  <button
                    type="button"
                    onClick={() => onAdjust(selectedReason)}
                    disabled={!canRate}
                    className="text-xs font-medium text-primary underline underline-offset-2 disabled:opacity-50"
                  >
                    Try again with this feedback
                  </button>
                )}
              </div>
            ) : (
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xs text-muted-foreground">
                  Optional: rate this reply. Ratings are aggregated without chat text or images.
                </span>
                <button
                  type="button"
                  onClick={() => submitRating("helpful")}
                  disabled={!canRate || feedbackState !== "idle"}
                  aria-label="Rate this response helpful"
                  title="Helpful"
                  className="p-1 rounded text-muted-foreground hover:text-primary disabled:opacity-50"
                >
                  <ThumbsUp className="w-4 h-4" />
                </button>
                <button
                  type="button"
                  onClick={() => setFeedbackState("choosing_reason")}
                  disabled={!canRate || feedbackState !== "idle"}
                  aria-label="Rate this response not helpful"
                  title="Not helpful"
                  className="p-1 rounded text-muted-foreground hover:text-destructive disabled:opacity-50"
                >
                  <ThumbsDown className="w-4 h-4" />
                </button>
                {feedbackState === "choosing_reason" && (
                  <div className="w-full space-y-2 pt-1">
                    <p className="text-xs text-muted-foreground">
                      What would make it better? This reason is counted in aggregate only.
                    </p>
                    <div className="flex flex-wrap gap-2">
                      {FEEDBACK_REASON_OPTIONS.map(({ value, label }) => (
                        <button
                          key={value}
                          type="button"
                          aria-pressed={selectedReason === value}
                          onClick={() => setSelectedReason(value)}
                          className={`rounded-full border px-2.5 py-1 text-xs ${
                            selectedReason === value
                              ? "border-primary bg-primary/10 text-primary"
                              : "border-border text-muted-foreground hover:text-foreground"
                          }`}
                        >
                          {label}
                        </button>
                      ))}
                      <button
                        type="button"
                        onClick={() => submitRating("not_helpful", selectedReason || undefined)}
                        disabled={!canRate || !selectedReason || feedbackState === "sending"}
                        className="rounded-full bg-primary px-2.5 py-1 text-xs text-primary-foreground disabled:opacity-50"
                      >
                        Send feedback
                      </button>
                    </div>
                  </div>
                )}
                {feedbackError && (
                  <span role="alert" className="text-xs text-destructive">
                    Could not send your rating. Please try again.
                  </span>
                )}
              </div>
            )}
          </div>
        )}
      </div>
      {!isUser && canSpeak && message.content && (
        <button
          type="button"
          onClick={toggleRead}
          aria-label={isReading ? "Stop reading" : "Read aloud"}
          title={isReading ? "Stop reading" : "Read aloud"}
          className={`shrink-0 self-start mt-1.5 p-1.5 rounded-lg transition-colors ${
            isReading
              ? "text-primary bg-primary/10"
              : "text-muted-foreground hover:text-foreground hover:bg-muted"
          }`}
        >
          {isReading ? <Square className="w-3.5 h-3.5" /> : <Volume2 className="w-3.5 h-3.5" />}
        </button>
      )}
    </motion.div>
  );
}
