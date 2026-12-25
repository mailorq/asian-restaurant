import { useState, type FormEvent } from "react";
import { Icon } from "./Icon";
import type { AssistantDraft as Draft } from "../api/assistant";
import { ApiError } from "../api/client";
import { useConfirmDraft, useLastAddress } from "../api/orders";
import { formatPrice } from "../lib/menu";
import { formatUaPhone } from "../lib/phone";
import { useAuth } from "../stores/auth";
import { useUI } from "../stores/ui";

const PAYMENTS = [
  { value: "cash", label: "Наличными" },
  { value: "card", label: "Картой" },
] as const;

interface Props {
  draft: Draft;
  // the order this draft became; kept by the conversation, since the card goes away with a closed panel
  placed?: number;
  onPlaced: (orderId: number) => void;
}

// the address and the name stay between this form and the storefront: the assistant is never told them
export function AssistantDraft({ draft, placed, onPlaced }: Props) {
  const user = useAuth((s) => s.user);
  const navigate = useUI((s) => s.navigate);
  const { data: last } = useLastAddress(Boolean(user) && placed === undefined);
  const confirm = useConfirmDraft();
  // null until the customer types, so what is known about them can still arrive
  const [address, setAddress] = useState<string | null>(null);
  const [name, setName] = useState<string | null>(null);
  const [payment, setPayment] = useState<"cash" | "card">("cash");
  const shownAddress = address ?? last?.address ?? "";
  const shownName = name ?? user?.name ?? "";
  const refused = confirm.error instanceof ApiError && confirm.error.status === 409;
  const body = confirm.error instanceof ApiError ? (confirm.error.body as { message?: string } | null) : null;

  function submit(e: FormEvent) {
    e.preventDefault();
    if (confirm.isPending) return;
    confirm.mutate(
      {
        draftId: draft.draft_id,
        address: shownAddress.trim(),
        recipient_name: shownName.trim(),
        payment_method: payment,
      },
      { onSuccess: (order) => onPlaced(order.id) },
    );
  }

  return (
    <div className="rounded-2xl border border-border bg-surface p-4">
      <ul className="space-y-1.5 text-sm">
        {draft.items.map((line) => (
          <li key={line.product_id} className="flex justify-between gap-3">
            <span>
              {line.name} × {line.quantity}
            </span>
            <span className="tnum shrink-0">{formatPrice(line.price * line.quantity)}</span>
          </li>
        ))}
      </ul>
      <p className="mt-3 flex justify-between border-t border-border pt-3 font-semibold">
        <span>К оплате</span>
        <span className="tnum">{formatPrice(draft.total)}</span>
      </p>

      {placed !== undefined ? (
        <div className="mt-3">
          <p role="status" className="flex items-center gap-2 font-medium">
            <Icon name="check" size={17} /> Заказ №{placed} оформлен
          </p>
          <button onClick={() => navigate({ name: "orders" })} className="btn btn-secondary mt-3 h-11 w-full">
            Мои заказы
          </button>
        </div>
      ) : (
        <form onSubmit={submit} className="mt-4 flex flex-col gap-3">
          <label className="block">
            <span className="field-label">Имя получателя</span>
            <input
              required
              maxLength={150}
              value={shownName}
              onChange={(e) => setName(e.target.value)}
              autoComplete="name"
              className="input"
            />
          </label>
          <label className="block">
            <span className="field-label">Адрес доставки</span>
            <input
              required
              minLength={5}
              maxLength={500}
              value={shownAddress}
              onChange={(e) => setAddress(e.target.value)}
              placeholder="ул. Пушкина, 12, кв. 3"
              autoComplete="street-address"
              className="input"
            />
          </label>
          <fieldset>
            <legend className="field-label">Оплата</legend>
            <div className="flex gap-5">
              {PAYMENTS.map((option) => (
                <label key={option.value} className="flex min-h-11 cursor-pointer items-center gap-2 text-sm">
                  <input
                    type="radio"
                    name={`payment-${draft.draft_id}`}
                    checked={payment === option.value}
                    onChange={() => setPayment(option.value)}
                    className="accent-accent h-4 w-4"
                  />
                  {option.label}
                </label>
              ))}
            </div>
          </fieldset>
          <p className="text-sm text-muted">
            Телефон: {user?.phone ? formatUaPhone(user.phone) : "не указан в аккаунте"}
          </p>
          {confirm.error && (
            <p role="alert" className="text-sm text-danger">
              {body?.message ?? confirm.error.message}
            </p>
          )}
          {!refused && (
            <button type="submit" disabled={confirm.isPending} className="btn btn-primary h-12 w-full">
              {confirm.isPending ? "Оформляем заказ" : "Подтвердить заказ"}
            </button>
          )}
        </form>
      )}
    </div>
  );
}
