import { useRef, useState } from "react";
import type { AtlasApi } from "../api/client";
import type {
  ActionRefusalReason,
  ResearchRequestView,
  SpecificationView,
  SplitRole,
} from "../api/types";

/** What the operator chose: one backend specification row, exactly as received, and a role. */
export interface Draft {
  specification: SpecificationView;
  role: SplitRole;
}

/**
 * The submission state machine.
 *
 *   idle -> review -> submitting -> accepted | refused | request_failed
 *   request_failed -> submitting (Retry, the same key)
 *   review | accepted | refused | request_failed -> idle (Edit / New request)
 *
 * The request key is made once, when a reviewed request is first submitted,
 * and travels with that attempt: a retry of an uncertain submission sends the
 * same key, so the backend can answer with the request it may already hold.
 * Going back to edit drops it; the next submission is a new request with a
 * new key. "accepted" means the API recorded the request - never that the
 * research succeeded; `request.status` says where it is.
 */
export type Submission =
  | { phase: "idle" }
  | { phase: "review"; draft: Draft }
  | { phase: "submitting"; draft: Draft; key: string }
  | { phase: "accepted"; draft: Draft; replayed: boolean; request: ResearchRequestView }
  | { phase: "refused"; draft: Draft; reason: ActionRefusalReason; pendingRunRequestId: string | null }
  | { phase: "request_failed"; draft: Draft; key: string; requestId: string | null };

/** A new Idempotency-Key: a random UUID (36 characters of hex digits and '-'). */
export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

export interface ResearchSubmission {
  submission: Submission;
  review: (draft: Draft) => void;
  submit: () => void;
  retry: () => void;
  edit: () => void;
}

/**
 * `onSettled` runs once after every answer (or failure to get one), so the
 * page can re-read the persisted requests. There is no timer and no polling.
 */
export function useResearchSubmission(api: AtlasApi, onSettled: () => void): ResearchSubmission {
  const [submission, setSubmission] = useState<Submission>({ phase: "idle" });
  // Set synchronously before the request leaves, so a second click that lands
  // before React re-renders (and disables the button) sends nothing.
  const inFlight = useRef(false);

  function send(draft: Draft, key: string) {
    inFlight.current = true;
    setSubmission({ phase: "submitting", draft, key });
    api
      .submitResearchRun(
        {
          specification_id: draft.specification.specification_id,
          specification_version: draft.specification.specification_version,
          split_role: draft.role,
        },
        key,
      )
      .then(
        (result) => {
          if (result.outcome === "accepted") {
            setSubmission({ phase: "accepted", draft, replayed: result.replayed, request: result.request });
          } else if (result.outcome === "refused") {
            setSubmission({
              phase: "refused",
              draft,
              reason: result.reason,
              pendingRunRequestId: result.pendingRunRequestId,
            });
          } else {
            setSubmission({ phase: "request_failed", draft, key, requestId: result.requestId });
          }
        },
        () => setSubmission({ phase: "request_failed", draft, key, requestId: null }),
      )
      .finally(() => {
        inFlight.current = false;
        onSettled();
      });
  }

  return {
    submission,
    review(draft) {
      if (inFlight.current) return;
      setSubmission({ phase: "review", draft });
    },
    submit() {
      if (inFlight.current || submission.phase !== "review") return;
      send(submission.draft, newIdempotencyKey());
    },
    retry() {
      if (inFlight.current || submission.phase !== "request_failed") return;
      send(submission.draft, submission.key);
    },
    edit() {
      if (inFlight.current) return;
      setSubmission({ phase: "idle" });
    },
  };
}
