import { QUICK_PROMPTS, SelfReportedFeeling, SupportStyle } from "@/lib/chat-types";
import { motion } from "framer-motion";

const zenaAvatar = `${import.meta.env.BASE_URL}favicon.png`;

interface WelcomeScreenProps {
  onPromptSelect: (prompt: string) => void;
  supportStyle: SupportStyle;
  selfReportedFeeling: SelfReportedFeeling | "";
  onSupportStyleChange: (style: SupportStyle) => void;
  onFeelingChange: (feeling: SelfReportedFeeling | "") => void;
}

export function WelcomeScreen({
  onPromptSelect,
  supportStyle,
  selfReportedFeeling,
  onSupportStyleChange,
  onFeelingChange,
}: WelcomeScreenProps) {
  return (
    <div className="flex min-h-full flex-col items-center justify-center px-6 py-8">
      <motion.div
        initial={{ opacity: 0, scale: 0.9 }}
        animate={{ opacity: 1, scale: 1 }}
        transition={{ duration: 0.5 }}
        className="mb-6 text-center"
      >
        <img
          src={zenaAvatar}
          alt="Zeni logo"
          className="w-24 h-24 rounded-3xl object-cover mx-auto mb-6 shadow-md"
        />
        <h1 className="font-display text-3xl font-semibold text-foreground mb-2">
          Hello, I'm Zeni
        </h1>
        <p className="text-muted-foreground text-sm max-w-sm">
          Your mental health companion. I'm here to listen, support, and help you
          find balance with your mood and wellbeing.
        </p>
      </motion.div>

      <div className="mb-5 w-full max-w-lg rounded-2xl border border-border bg-card/60 p-4">
        <p className="mb-3 text-sm font-medium text-foreground">
          Personalize your first reply (optional)
        </p>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="text-xs font-medium text-muted-foreground">
            Response style
            <select
              value={supportStyle}
              onChange={(event) => {
                const value = event.target.value;
                onSupportStyleChange(
                  value === "listen" || value === "reflect" || value === "next_step"
                    ? value
                    : "balanced",
                );
              }}
              className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/30"
            >
              <option value="balanced">Balanced (default)</option>
              <option value="listen">Just listen</option>
              <option value="reflect">Help me reflect</option>
              <option value="next_step">Suggest one small next step</option>
            </select>
          </label>
          <label className="text-xs font-medium text-muted-foreground">
            Optional check-in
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
                  onFeelingChange(value);
                }
              }}
              className="mt-1 block w-full rounded-lg border border-border bg-background px-3 py-2 text-sm text-foreground focus:outline-none focus:ring-2 focus:ring-primary/30"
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
        <p className="mb-0 mt-2 text-[11px] text-muted-foreground">
          These choices go with your first message. A check-in is not added to Mood Tracker.
        </p>
      </div>

      <p className="mb-3 text-center text-xs text-muted-foreground">
        Choose a topic to begin, or type your own message below.
      </p>
      <div className="grid grid-cols-2 sm:grid-cols-3 gap-3 max-w-lg w-full">
        {QUICK_PROMPTS.map((qp, i) => (
          <motion.button
            key={i}
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ delay: 0.1 + i * 0.05, duration: 0.3 }}
            onClick={() => onPromptSelect(qp.prompt)}
            className="flex flex-col items-center gap-2 p-4 rounded-xl bg-card border border-border hover:border-primary/40 hover:bg-zen-sage-light transition-all duration-200 group cursor-pointer"
          >
            <span className="text-2xl">{qp.icon}</span>
            <span className="text-xs font-medium text-muted-foreground group-hover:text-foreground transition-colors">
              {qp.label}
            </span>
          </motion.button>
        ))}
      </div>
    </div>
  );
}
