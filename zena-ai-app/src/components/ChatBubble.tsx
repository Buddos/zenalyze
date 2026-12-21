import { Message } from "@/lib/chat-types";
import ReactMarkdown from "react-markdown";
import { motion } from "framer-motion";
import { Volume2, Square } from "lucide-react";

interface ChatBubbleProps {
  message: Message;
  isReading: boolean;
  onRead: (text: string, id: string) => void;
  onStopReading: () => void;
  canSpeak: boolean;
}

const zenaAvatar = `${import.meta.env.BASE_URL}favicon.png`;

export function ChatBubble({ message, isReading, onRead, onStopReading, canSpeak }: ChatBubbleProps) {
  const isUser = message.role === "user";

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
          message.content && <p className="text-sm leading-relaxed whitespace-pre-wrap">{message.content}</p>
        ) : (
          <div className="prose prose-sm max-w-none text-card-foreground prose-p:my-1 prose-ul:my-1 prose-li:my-0 prose-headings:my-2 prose-strong:text-foreground">
            <ReactMarkdown>{message.content}</ReactMarkdown>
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
