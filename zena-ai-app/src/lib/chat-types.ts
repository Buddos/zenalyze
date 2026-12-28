export type Message = {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: Date;
  images?: string[]; // data URLs for attached images (user messages only)
  supportStyle?: SupportStyle;
  selfReportedFeeling?: SelfReportedFeeling;
};

export type FeedbackRating = "helpful" | "not_helpful";

export type SupportStyle = "balanced" | "listen" | "reflect" | "next_step";
export type SelfReportedFeeling =
  | "low"
  | "anxious"
  | "overwhelmed"
  | "grieving"
  | "okay"
  | "hopeful";
export type FeedbackReason =
  | "too_generic"
  | "not_relevant"
  | "unclear"
  | "inaccurate";

export const FEEDBACK_REASON_OPTIONS: { value: FeedbackReason; label: string }[] = [
  { value: "too_generic", label: "Too generic" },
  { value: "not_relevant", label: "Not relevant" },
  { value: "unclear", label: "Unclear" },
  { value: "inaccurate", label: "Possibly inaccurate" },
];

export type ChatOptions = {
  supportStyle?: SupportStyle;
  selfReportedFeeling?: SelfReportedFeeling;
  responseAdjustment?: FeedbackReason;
};

export type MoodOption = {
  emoji: string;
  label: string;
  value: number;
};

export const MOOD_OPTIONS: MoodOption[] = [
  { emoji: "😢", label: "Struggling", value: 1 },
  { emoji: "😔", label: "Low", value: 2 },
  { emoji: "😐", label: "Okay", value: 3 },
  { emoji: "🙂", label: "Good", value: 4 },
  { emoji: "😊", label: "Great", value: 5 },
];

export const QUICK_PROMPTS = [
  { icon: "💬", label: "Relationships", prompt: "Tell me something about your relationship today — what's on your mind?" },
  { icon: "😴", label: "Trouble sleeping", prompt: "I've been struggling to fall asleep lately. What can I try tonight?" },
  { icon: "🌬️", label: "Feeling anxious", prompt: "I'm feeling anxious right now. Can you help me calm down?" },
  { icon: "🆕", label: "Create an account", prompt: "How do I create a Zenalyze account and get started?" },
  { icon: "🧭", label: "Navigate the app", prompt: "Help me find my way around the Zenalyze platform." },
  { icon: "🕯️", label: "Coping with grief", prompt: "I'm coping with a loss and could use some support. Can I talk about what I'm feeling?" },
];
