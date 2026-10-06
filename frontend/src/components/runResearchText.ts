import type { ActionRefusalReason, RunRequestStatus, SpecificationView } from "../api/types";

/** Run Research words and identity. Display only; nothing here decides a status. */

/** A specification's identity: its exact id and version, never its position in a page. */
export function specificationKey(row: SpecificationView): string {
  return JSON.stringify([row.specification_id, row.specification_version]);
}

/** What an accepted request's backend status means. Accepted alone never means succeeded. */
export const STATUS_MESSAGE: Record<RunRequestStatus, string> = {
  queued: "Accepted and queued. It will run when the scheduler service processes it.",
  running: "Accepted and running.",
  succeeded: "Research succeeded.",
  skipped: "Research finished with status: skipped.",
  failed: "Research finished with status: failed.",
};

/** Each refusal in words. The backend's own detail text is never shown. */
export const REFUSAL_MESSAGE: Record<ActionRefusalReason, string> = {
  host_not_allowed: "The API accepts this request only on a loopback address. Open the dashboard at localhost or 127.0.0.1.",
  origin_not_allowed: "The API accepts this request only from the dashboard's own local address.",
  actions_disabled: "New research run requests are turned off on this API.",
  unsupported_media_type: "The API did not accept the request format.",
  invalid_idempotency_key: "The API did not accept the request key.",
  request_too_large: "The request was larger than the API accepts.",
  invalid_request: "The API did not accept the request.",
  unknown_specification: "The API has no specification with this ID and version.",
  specification_not_runnable: "This specification version is not accepted, so it cannot be run.",
  idempotency_key_reused: "This request key was already used for a different request.",
  run_already_pending: "A request for this specification and role is already queued or running.",
  queue_full: "The limit of active research run requests is reached. Try again when one has finished.",
};
