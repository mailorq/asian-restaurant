import { useQuery } from "@tanstack/react-query";

import { ApiError, api } from "./client";
import { currentSession } from "../lib/session";
import type { Category } from "../lib/menu";

export type AssistantMode = "customer" | "staff";

export interface AssistantCard {
  product_id: number;
  category: Category;
  name: string;
  price: number;
  image: string | null;
  available: boolean;
  allergens: string[];
  allergens_declared: boolean;
  reason: string;
}

export interface AssistantDraft {
  draft_id: string;
  items: { product_id: number; name: string; quantity: number; price: number }[];
  total: number;
  expires_at: string;
}

export interface AssistantAnswer {
  message_id: string;
  conversation_id: string;
  status: "answered" | "need_clarification" | "no_data" | "refused";
  answer: string;
  cards: AssistantCard[];
  sources: { title: string; section: string }[];
  notice: string;
  // an order counted for the customer; it is placed only by their own confirmation
  draft: AssistantDraft | null;
  cart_changed: boolean;
}

export interface Question {
  mode: AssistantMode;
  conversationId: string;
  // the same id on a repeat: the answer is not made, or counted, a second time
  messageId: string;
  text: string;
  productId?: number;
}

export function useAssistantEnabled(): boolean {
  const { data } = useQuery({
    queryKey: ["assistant"],
    queryFn: () => api<{ enabled: boolean }>("/assistant"),
    staleTime: Infinity,
    retry: false,
  });
  return data?.enabled ?? false;
}

// a token speaks for the account it was issued to, so it is kept no longer than that account's session
interface Tokens {
  token: string;
  // for the cart of a signed in customer; the assistant hands it on to the storefront
  orders_token: string | null;
}
let held: (Tokens & { session: number; mode: AssistantMode; until: number }) | null = null;

async function tokensFor(mode: AssistantMode, session: number, renew = false): Promise<Tokens> {
  if (!renew && held?.session === session && held.mode === mode && held.until > Date.now()) return held;
  const issued = await api<Tokens & { expires_in: number }>(
    "/assistant/token",
    { method: "POST", body: JSON.stringify({ mode }) },
    session,
  );
  const { token, orders_token, expires_in } = issued;
  held = { session, mode, token, orders_token, until: Date.now() + (expires_in - 30) * 1000 };
  return held;
}

export async function ask(question: Question): Promise<AssistantAnswer> {
  const session = currentSession();
  const send = async ({ token, orders_token }: Tokens) => {
    try {
      return await fetch("/assistant-api/chat", {
        method: "POST",
        // the token alone says who asks, the session stays between the page and the storefront
        credentials: "omit",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
          ...(orders_token ? { "X-Orders-Token": orders_token } : {}),
        },
        body: JSON.stringify({
          conversation_id: question.conversationId,
          message_id: question.messageId,
          message: question.text,
          context: { product_id: question.productId ?? null },
        }),
      });
    } catch {
      throw new ApiError("Помощник недоступен. Проверьте соединение", 0);
    }
  };
  let response = await send(await tokensFor(question.mode, session));
  if (response.status === 401) response = await send(await tokensFor(question.mode, session, true));
  const body = response.headers.get("content-type")?.includes("application/json")
    ? await response.json().catch(() => null)
    : null;
  if (session !== currentSession()) throw new ApiError("Сеанс сменился", 0);
  if (!response.ok || !body) {
    const detail = typeof body?.detail === "string" ? body.detail : "Помощник временно недоступен";
    throw new ApiError(detail, response.status, body);
  }
  return body as AssistantAnswer;
}
