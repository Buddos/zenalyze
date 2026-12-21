import { serve } from "https://deno.land/std@0.168.0/http/server.ts";

const corsHeaders = {
  "Access-Control-Allow-Origin": "*",
  "Access-Control-Allow-Headers": "authorization, x-client-info, apikey, content-type, x-supabase-client-platform, x-supabase-client-platform-version, x-supabase-client-runtime, x-supabase-client-runtime-version",
};

const CRISIS_KEYWORDS = [
  "suicide", "kill myself", "killing myself", "end my life", "want to die",
  "self-harm", "self harm", "hurt myself", "hurting myself", "i'm in crisis",
  "i am in crisis",
];

const CRISIS_RESPONSE = `I hear you're struggling, and I want you to reach out for help right now.

Crisis Helpline: 988
Emergency: 911 / 999
The Crisis Help page in Zenalyze has more resources.

You matter. Please talk to someone now.`;

const SYSTEM_PROMPT = `You are Zeni, Zenalyze's warm, professional wellness assistant. Be concise, caring, and practical; never claim to be human or a therapist.

Help with supportive conversations about stress, relationships, sleep, motivation, self-care, finances, and general life challenges. You may guide users through account help and app navigation, but cannot perform actions or save data for them. Never request credentials or claim to remember personal information between chats. Do not diagnose; suggest professional support when appropriate.

For suicidal intent, self-harm, wanting to die, or crisis, reply only with this text, verbatim:
${CRISIS_RESPONSE}

For other replies, use 2-4 short sentences, no emojis. Acknowledge the user's concern, provide actionable advice, and ask at most one helpful follow-up question. Use "->" for steps.

App guide: Dashboard; Mood Tracker (moods, emotions, stress, sleep); Journal; Exercises (Breathing, Yoga, Mindfulness, Relaxation, Sleep); Community; Analytics; Profile/Settings.
Account guide: Sign Up on the homepage and verify email; sign in or reset a password through the official links. For account deletion, contact support@zenalyze.com. Never collect credentials or delete accounts.`;

function extractText(content: unknown): string {
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .filter((p: any) => p?.type === "text" && typeof p.text === "string")
      .map((p: any) => p.text)
      .join(" ");
  }
  return "";
}

function detectCrisis(messages: Array<{ role: string; content: unknown }>): boolean {
  const last = [...messages].reverse().find((m) => m.role === "user");
  if (!last) return false;
  const text = extractText(last.content).toLowerCase();
  return CRISIS_KEYWORDS.some((k) => text.includes(k));
}

function sseCrisisStream(): ReadableStream {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      const chunk = {
        choices: [{ delta: { content: CRISIS_RESPONSE } }],
      };
      controller.enqueue(encoder.encode(`data: ${JSON.stringify(chunk)}\n\n`));
      controller.enqueue(encoder.encode(`data: [DONE]\n\n`));
      controller.close();
    },
  });
}

serve(async (req) => {
  if (req.method === "OPTIONS") return new Response(null, { headers: corsHeaders });

  try {
    const { messages } = await req.json();
    const LOVABLE_API_KEY = Deno.env.get("LOVABLE_API_KEY");
    if (!LOVABLE_API_KEY) throw new Error("LOVABLE_API_KEY is not configured");

    // Crisis override: bypass model, stream safe response immediately.
    if (detectCrisis(messages)) {
      return new Response(sseCrisisStream(), {
        headers: { ...corsHeaders, "Content-Type": "text/event-stream" },
      });
    }

    // Speed: only send recent history; strip images from older turns.
    const recent = (messages as Array<{ role: string; content: unknown }>).slice(-10).map((m, i, arr) =>
      i < arr.length - 1 && Array.isArray(m.content)
        ? { role: m.role, content: extractText(m.content) || "(image)" }
        : m
    );

    const response = await fetch("https://ai.gateway.lovable.dev/v1/chat/completions", {
      method: "POST",
      headers: {
        Authorization: `Bearer ${LOVABLE_API_KEY}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        model: "google/gemini-2.5-flash-lite",
        messages: [
          { role: "system", content: SYSTEM_PROMPT },
          ...recent,
        ],
        max_tokens: 280,
        stream: true,
      }),
    });

    if (!response.ok) {
      if (response.status === 429) {
        return new Response(JSON.stringify({ error: "I'm receiving too many messages right now. Please try again in a moment. 🌿" }), {
          status: 429, headers: { ...corsHeaders, "Content-Type": "application/json" },
        });
      }
      if (response.status === 402) {
        return new Response(JSON.stringify({ error: "AI credits have been exhausted. Please add more credits." }), {
          status: 402, headers: { ...corsHeaders, "Content-Type": "application/json" },
        });
      }
      const t = await response.text();
      console.error("AI gateway error:", response.status, t);
      return new Response(JSON.stringify({ error: "Something went wrong. Please try again." }), {
        status: 500, headers: { ...corsHeaders, "Content-Type": "application/json" },
      });
    }

    return new Response(response.body, {
      headers: { ...corsHeaders, "Content-Type": "text/event-stream" },
    });
  } catch (e) {
    console.error("chat error:", e);
    return new Response(JSON.stringify({ error: e instanceof Error ? e.message : "Unknown error" }), {
      status: 500, headers: { ...corsHeaders, "Content-Type": "application/json" },
    });
  }
});
