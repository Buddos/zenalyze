import { QUICK_PROMPTS } from "@/lib/chat-types";
import { motion } from "framer-motion";

const zenaAvatar = `${import.meta.env.BASE_URL}favicon.png`;

interface WelcomeScreenProps {
  onPromptSelect: (prompt: string) => void;
}

export function WelcomeScreen({ onPromptSelect }: WelcomeScreenProps) {
  return (
    <div className="flex flex-col items-center justify-center h-full px-6 py-12">
      <motion.div
        initial={{ opacity: 0, scale: 0.9 }}
        animate={{ opacity: 1, scale: 1 }}
        transition={{ duration: 0.5 }}
        className="text-center mb-10"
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
          find balance — with your mood, finances, and wellbeing.
        </p>
      </motion.div>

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
