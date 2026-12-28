import { useState, useRef, useEffect } from "react";
import {
  Send,
  Image as ImageIcon,
  Camera,
  X,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { toast } from "@/hooks/use-toast";
import { ChatOptions, SelfReportedFeeling, SupportStyle } from "@/lib/chat-types";

interface ChatInputProps {
  onSend: (message: string, images?: string[], options?: ChatOptions) => void;
  isLoading: boolean;
}

const MAX_IMAGE_BYTES = 4 * 1024 * 1024; // 4MB
const MAX_IMAGE_PAYLOAD_CHARS = 2 * 1024 * 1024;

function fileToDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(r.result as string);
    r.onerror = () => reject(r.error);
    r.readAsDataURL(file);
  });
}

export function ChatInput({ onSend, isLoading }: ChatInputProps) {
  const [input, setInput] = useState("");
  const [images, setImages] = useState<string[]>([]);
  const [supportStyle, setSupportStyle] = useState<SupportStyle>("balanced");
  const [selfReportedFeeling, setSelfReportedFeeling] = useState<SelfReportedFeeling | "">("");
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const cameraInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (textareaRef.current) {
      textareaRef.current.style.height = "auto";
      textareaRef.current.style.height =
        Math.max(44, Math.min(textareaRef.current.scrollHeight, 120)) + "px";
    }
  }, [input]);

  const handleFiles = async (files: FileList | null) => {
    if (!files) return;
    const next: string[] = [];
    let totalChars = images.reduce((total, image) => total + image.length, 0);
    for (const f of Array.from(files)) {
      if (!f.type.startsWith("image/")) continue;
      if (f.size > MAX_IMAGE_BYTES) {
        toast({ title: "Image too large", description: `${f.name} exceeds 4MB.`, variant: "destructive" });
        continue;
      }
      try {
        const dataUrl = await fileToDataUrl(f);
        if (totalChars + dataUrl.length > MAX_IMAGE_PAYLOAD_CHARS) {
          toast({
            title: "Attachments too large",
            description: "Attached images together may use up to 2MB.",
            variant: "destructive",
          });
          continue;
        }
        if (images.length + next.length >= 4) {
          toast({
            title: "Too many images",
            description: "Attach up to four images per message.",
            variant: "destructive",
          });
          break;
        }
        next.push(dataUrl);
        totalChars += dataUrl.length;
      } catch {
        toast({ title: "Couldn't read image", variant: "destructive" });
      }
    }
    if (next.length) setImages((prev) => [...prev, ...next].slice(0, 4));
  };

  const handleSubmit = () => {
    const trimmed = input.trim();
    if ((!trimmed && images.length === 0) || isLoading) return;
    onSend(trimmed || "What do you see in this image?", images, {
      supportStyle,
      ...(selfReportedFeeling ? { selfReportedFeeling } : {}),
    });
    setInput("");
    setImages([]);
    setSupportStyle("balanced");
    setSelfReportedFeeling("");
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  return (
    <div className="border-t border-border bg-background/80 backdrop-blur-sm">
      <div className="grid gap-2 px-3 pt-3 sm:grid-cols-2 sm:px-4">
        <label className="text-xs font-medium text-muted-foreground">
          Response style for this reply
          <select
            value={supportStyle}
            onChange={(event) => {
              const value = event.target.value;
              setSupportStyle(
                value === "listen" || value === "reflect" || value === "next_step"
                  ? value
                  : "balanced",
              );
            }}
            disabled={isLoading}
            className="mt-1 block w-full rounded-lg border border-border bg-card px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/30 disabled:opacity-50"
          >
            <option value="balanced">Balanced (default)</option>
            <option value="listen">Just listen</option>
            <option value="reflect">Help me reflect</option>
            <option value="next_step">Suggest one small next step</option>
          </select>
        </label>
        <label className="text-xs font-medium text-muted-foreground">
          Optional check-in to share with this message
          <select
            value={selfReportedFeeling}
            onChange={(event) => {
              const value = event.target.value;
              if (
                value === "" ||
                value === "low" ||
                value === "anxious" ||
                value === "overwhelmed" ||
                value === "grieving" ||
                value === "okay" ||
                value === "hopeful"
              ) {
                setSelfReportedFeeling(value);
              }
            }}
            disabled={isLoading}
            className="mt-1 block w-full rounded-lg border border-border bg-card px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/30 disabled:opacity-50"
          >
            <option value="">No check-in</option>
            <option value="low">Feeling low</option>
            <option value="anxious">Feeling anxious</option>
            <option value="overwhelmed">Feeling overwhelmed</option>
            <option value="grieving">Grieving a loss</option>
            <option value="okay">Feeling okay</option>
            <option value="hopeful">Feeling hopeful</option>
          </select>
        </label>
      </div>
      <p className="px-3 pt-1 text-[11px] text-muted-foreground sm:px-4">
        These choices apply only to your next reply; a check-in is not added to Mood Tracker.
      </p>
      {images.length > 0 && (
        <div className="flex gap-2 px-4 pt-3 flex-wrap">
          {images.map((src, i) => (
            <div key={i} className="relative w-16 h-16 rounded-lg overflow-hidden border border-border group">
              <img src={src} alt={`attachment ${i + 1}`} className="w-full h-full object-cover" />
              <button
                type="button"
                onClick={() => setImages((p) => p.filter((_, idx) => idx !== i))}
                className="absolute top-0.5 right-0.5 bg-background/80 rounded-full p-0.5 opacity-0 group-hover:opacity-100 transition"
                aria-label="Remove image"
              >
                <X className="w-3 h-3" />
              </button>
            </div>
          ))}
        </div>
      )}

      <div className="flex items-end gap-1.5 p-3 sm:gap-2 sm:p-4">
        {/* Hidden inputs */}
        <input
          ref={fileInputRef}
          type="file"
          accept="image/*"
          multiple
          className="hidden"
          onChange={(e) => {
            handleFiles(e.target.files);
            e.target.value = "";
          }}
        />
        <input
          ref={cameraInputRef}
          type="file"
          accept="image/*"
          capture="environment"
          className="hidden"
          onChange={(e) => {
            handleFiles(e.target.files);
            e.target.value = "";
          }}
        />

        <Button
          type="button"
          size="icon"
          variant="ghost"
          className="rounded-xl h-9 w-9 flex-shrink-0"
          disabled={isLoading}
          onClick={() => fileInputRef.current?.click()}
          aria-label="Upload a photo"
          title="Upload a photo"
        >
          <ImageIcon className="w-4 h-4" />
        </Button>
        <Button
          type="button"
          size="icon"
          variant="ghost"
          className="rounded-xl h-9 w-9 flex-shrink-0"
          disabled={isLoading}
          onClick={() => cameraInputRef.current?.click()}
          aria-label="Take a photo"
          title="Take a photo"
        >
          <Camera className="w-4 h-4" />
        </Button>

        <textarea
          ref={textareaRef}
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="Share what's on your mind..."
          rows={1}
          className="flex-1 min-w-0 resize-none bg-card border border-border rounded-xl px-3 py-2.5 sm:px-4 sm:py-3 text-sm sm:text-base text-foreground placeholder:text-muted-foreground focus:outline-none focus:ring-2 focus:ring-primary/30 transition-all"
          disabled={isLoading}
        />

        <Button
          onClick={handleSubmit}
          disabled={(!input.trim() && images.length === 0) || isLoading}
          size="icon"
          className="rounded-xl h-10 w-10 sm:h-11 sm:w-11 flex-shrink-0"
          aria-label="Send message"
        >
          <Send className="w-4 h-4" />
        </Button>
      </div>
    </div>
  );
}
