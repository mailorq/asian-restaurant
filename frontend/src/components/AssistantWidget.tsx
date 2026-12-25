import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import { AssistantDraft } from "./AssistantDraft";
import { Icon } from "./Icon";
import { ProductThumb } from "./ProductThumb";
import { ask, useAssistantEnabled, type AssistantAnswer, type AssistantCard, type AssistantMode } from "../api/assistant";
import { useAddItem } from "../api/cart";
import { allergensText, formatPrice } from "../lib/menu";
import { useUI } from "../stores/ui";

const COPY = {
  customer: {
    title: "Помощник Asian",
    intro: "Подскажу, что выбрать в меню и как пользоваться сайтом, соберу корзину и подготовлю заказ.",
    placeholder: "Например: что-нибудь острое без свинины",
    examples: ["Посоветуйте что-нибудь сытное", "Что есть без рыбы?", "Как отменить заказ?"],
  },
  staff: {
    title: "Помощник сотрудника",
    intro: "Подскажу, как выполнить действие в панели. Данные заказов и клиентов я не вижу.",
    placeholder: "Например: как изменить остаток",
    examples: ["Как перевести заказ в готовку?", "Почему нельзя отменить заказ?"],
  },
} as const;

const MAX_LENGTH = 1000;

interface Entry {
  id: string;
  question: string;
  answer?: AssistantAnswer;
  error?: string;
  // the order placed from the draft of this answer
  placed?: number;
}

function Dish({ card }: { card: AssistantCard }) {
  const navigate = useUI((s) => s.navigate);
  const addItem = useAddItem();
  return (
    <li className="flex gap-3 rounded-2xl border border-border bg-surface p-2.5">
      <ProductThumb
        category={card.category}
        name={card.name}
        image={card.image}
        iconSize={28}
        className="h-20 w-20 shrink-0 rounded-xl"
      />
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline justify-between gap-2">
          <button
            onClick={() => navigate({ name: "product", id: card.product_id })}
            className="text-left font-medium leading-snug underline-offset-4 hover:underline"
          >
            {card.name}
          </button>
          <span className="tnum shrink-0 text-sm font-semibold">{formatPrice(card.price)}</span>
        </div>
        {card.reason && <p className="mt-0.5 text-sm leading-snug">{card.reason}</p>}
        <p className="mt-0.5 text-xs text-muted">{allergensText(card)}</p>
        {card.available ? (
          <button
            onClick={() => addItem.mutate({ productId: card.product_id })}
            disabled={addItem.isPending}
            aria-label={`Добавить «${card.name}» в корзину`}
            className="btn btn-secondary mt-2 h-9 min-h-9 px-3.5 text-sm"
          >
            <Icon name={addItem.isSuccess ? "check" : "plus"} size={15} strokeWidth={2.2} />
            {addItem.isSuccess ? "Добавлено" : "В корзину"}
          </button>
        ) : (
          <p className="mt-2 text-sm text-muted">Нет в наличии</p>
        )}
      </div>
    </li>
  );
}

function Answer({ answer, placed, onPlaced }: { answer: AssistantAnswer; placed?: number; onPlaced: (id: number) => void }) {
  return (
    <div className="space-y-2.5">
      <p className="whitespace-pre-line leading-relaxed">{answer.answer}</p>
      {answer.cards.length > 0 && (
        <ul className="space-y-2">
          {answer.cards.map((card) => (
            <Dish key={card.product_id} card={card} />
          ))}
        </ul>
      )}
      {answer.draft && <AssistantDraft draft={answer.draft} placed={placed} onPlaced={onPlaced} />}
      {answer.notice && <p className="border-l-2 border-accent pl-3 text-sm">{answer.notice}</p>}
      {answer.sources.length > 0 && (
        <p className="text-xs text-muted">
          Из справки: {answer.sources.map((s) => `${s.title}, «${s.section}»`).join("; ")}
        </p>
      )}
    </div>
  );
}

export function AssistantWidget({ mode }: { mode: AssistantMode }) {
  const enabled = useAssistantEnabled();
  const view = useUI((s) => s.view);
  const [open, setOpen] = useState(false);
  const [entries, setEntries] = useState<Entry[]>([]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [conversationId] = useState(() => crypto.randomUUID());
  const titleId = useId();
  const field = useRef<HTMLTextAreaElement>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const log = useRef<HTMLDivElement>(null);
  const qc = useQueryClient();
  const copy = COPY[mode];

  useEffect(() => {
    if (open) field.current?.focus();
  }, [open]);

  useEffect(() => {
    log.current?.scrollTo({ top: log.current.scrollHeight });
  }, [entries, busy]);

  if (!enabled) return null;

  const change = (id: string, fields: Partial<Entry>) =>
    setEntries((all) => all.map((e) => (e.id === id ? { ...e, ...fields } : e)));

  async function send(entry: Entry) {
    setBusy(true);
    const update = (fields: Partial<Entry>) => change(entry.id, { answer: undefined, error: undefined, ...fields });
    update({});
    try {
      const answer = await ask({
        mode,
        conversationId,
        messageId: entry.id,
        text: entry.question,
        productId: view.name === "product" ? view.id : undefined,
      });
      update({ answer });
      if (answer.cart_changed) void qc.invalidateQueries({ queryKey: ["cart"] });
    } catch (e) {
      update({ error: e instanceof Error ? e.message : "Не получилось ответить" });
    } finally {
      setBusy(false);
    }
  }

  function submit(question: string) {
    const trimmed = question.trim();
    if (!trimmed || busy) return;
    const entry = { id: crypto.randomUUID(), question: trimmed };
    setEntries((all) => [...all, entry]);
    setText("");
    void send(entry);
  }

  function close() {
    setOpen(false);
    opener.current?.focus();
  }

  function onKey(e: KeyboardEvent<HTMLTextAreaElement>) {
    // enter that confirms a word in an input method is not a send
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit(text);
    }
  }

  return (
    <>
      <button
        ref={opener}
        onClick={() => setOpen(true)}
        aria-expanded={open}
        className={`btn btn-primary fixed bottom-[max(1rem,env(safe-area-inset-bottom))] right-4 z-50 shadow-lg sm:right-6 ${open ? "invisible" : ""}`}
      >
        <Icon name="chat" size={19} /> Спросить
      </button>

      {open && (
        <section
          role="dialog"
          aria-labelledby={titleId}
          onKeyDown={(e) => e.key === "Escape" && close()}
          className="anim-sheet fixed inset-x-0 bottom-0 z-50 flex h-[min(85dvh,44rem)] flex-col overflow-hidden rounded-t-3xl border border-border bg-bg shadow-lg sm:inset-x-auto sm:bottom-6 sm:right-6 sm:h-[min(80dvh,40rem)] sm:w-[25rem] sm:rounded-3xl"
        >
          <header className="flex items-center justify-between gap-3 border-b border-border py-2 pl-5 pr-2">
            <h2 id={titleId} className="font-display text-lg font-semibold">
              {copy.title}
            </h2>
            <button onClick={close} aria-label="Закрыть помощника" className="icon-btn">
              <Icon name="close" size={20} />
            </button>
          </header>

          <div ref={log} role="log" aria-live="polite" className="flex-1 space-y-5 overflow-y-auto px-5 py-4">
            <div>
              <p className="leading-relaxed">{copy.intro}</p>
              <p className="mt-1.5 text-sm text-muted">Отвечает ИИ и может ошибаться. Личные данные сюда не пишите.</p>
            </div>
            {entries.length === 0 && (
              <div className="flex flex-wrap gap-2">
                {copy.examples.map((example) => (
                  <button key={example} onClick={() => submit(example)} className="chip min-h-11 text-left hover:border-accent">
                    {example}
                  </button>
                ))}
              </div>
            )}
            {entries.map((entry) => (
              <div key={entry.id} className="space-y-3">
                <p className="ml-auto w-fit max-w-[85%] whitespace-pre-line break-words rounded-2xl rounded-br-md bg-surface-2 px-4 py-2.5">
                  {entry.question}
                </p>
                {entry.answer && (
                  <Answer
                    answer={entry.answer}
                    placed={entry.placed}
                    onPlaced={(placed) => change(entry.id, { placed })}
                  />
                )}
                {entry.error && (
                  <div role="alert" className="text-sm">
                    <p className="text-danger">{entry.error}</p>
                    <button onClick={() => void send(entry)} disabled={busy} className="btn btn-secondary mt-2 h-9 min-h-9 px-3.5">
                      Повторить
                    </button>
                  </div>
                )}
              </div>
            ))}
            {busy && <p className="text-sm text-muted">Ищу ответ…</p>}
          </div>

          <form
            onSubmit={(e: FormEvent) => {
              e.preventDefault();
              submit(text);
            }}
            className="flex items-end gap-2 border-t border-border bg-surface px-4 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-3"
          >
            <label htmlFor={`${titleId}-text`} className="sr-only">
              Ваш вопрос
            </label>
            <textarea
              ref={field}
              id={`${titleId}-text`}
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={onKey}
              rows={2}
              maxLength={MAX_LENGTH}
              placeholder={copy.placeholder}
              className="input h-auto flex-1 resize-none py-2.5"
            />
            <button type="submit" disabled={busy || !text.trim()} aria-label="Отправить" className="btn btn-primary h-11 w-11 shrink-0 p-0">
              <Icon name="arrowRight" size={19} />
            </button>
          </form>
        </section>
      )}
    </>
  );
}
