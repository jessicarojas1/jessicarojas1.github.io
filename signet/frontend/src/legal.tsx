/** Questions and texts that have legal meaning for senders and signers. */
import { useCallback } from "react";
import { ApiError, UserError, api } from "./api";
import type { Auth } from "./api";
import { useFeedback } from "./ui";

/** Send. When the kind of document may need paper, ask first and repeat with the answer. */
export function useLegalSend() {
  const { ask } = useFeedback();
  return useCallback(async <T,>(send: (confirmed: boolean) => Promise<T>): Promise<T> => {
    try {
      return await send(false);
    } catch (e) {
      if (!(e instanceof ApiError) || e.code !== "legal_warning") throw e;
      const rules = (e.details ?? []) as { name: string; note: string }[];
      const answer = await ask({
        title: "Is an electronic signature allowed?", action: "It is allowed, send", cancel: "Do not send",
        text: <><p>This kind of document may need a signature on paper.</p><ul>{rules.map((r) => <li key={r.name}><strong>{r.name}</strong>{r.note && `: ${r.note}`}</li>)}</ul><p>Ask your legal department when you are not sure. Your confirmation is recorded.</p></>,
      });
      if (answer === null) throw new UserError("The document was not sent.");
      return send(true);
    }
  }, [ask]);
}

const REQUESTS = {
  paper_copy: { title: "Ask for a paper copy", text: "The sender gets your message and decides how to send the copy. The document stays open.", reason: "Where should it be sent, or what do you need?", action: "Send request", done: "The sender was told that you need a paper copy." },
  withdraw_consent: { title: "Withdraw your consent", text: "You cannot sign electronically until you agree again. The sender is told. What you signed before stays valid.", reason: "Message to the sender", action: "Withdraw consent", done: "You withdrew your consent. The sender was told." },
};
export function useLegalRequest(id: string, auth: Auth) {
  const { ask, ok } = useFeedback();
  return async (kind: keyof typeof REQUESTS): Promise<boolean> => {
    const q = REQUESTS[kind];
    const answer = await ask({ ...q, danger: kind === "withdraw_consent", work: (note) => api.post(`/signing/${id}/legal-request`, { kind, note }, auth) });
    if (answer !== null) ok(q.done);
    return answer !== null;
  };
}

export const PrivacyNotice = ({ text }: { text?: string | null }) => text ? <details className="privacy"><summary>Privacy notice</summary><div className="disclosure prose" tabIndex={0} role="region" aria-label="Privacy notice">{text}</div></details> : null;
