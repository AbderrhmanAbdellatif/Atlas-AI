import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { createHttpApi, type AtlasApi } from "../api/client";
import {
  ACTION_REFUSAL_REASONS,
  RUN_REQUEST_STATUSES,
  type Page,
  type ResearchRequestView,
  type ResearchRunSubmission,
  type SpecificationView,
  type SubmissionResult,
} from "../api/types";
import { REFUSAL_MESSAGE, STATUS_MESSAGE } from "../components/runResearchText";
import {
  fakeApi,
  INFO,
  page,
  renderAt,
  RESEARCH_REQUESTS,
  researchRequest,
  SENTINEL_FIELDS,
  SENTINEL_TEXT,
  specification,
  SPECIFICATIONS,
} from "../test/fakeApi";
import { readSourceFiles } from "../test/sources";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;
const PENDING_ID = "9e8d7c6b-5a49-4382-9716-a5b4c3d2e1f0";
const ATTEMPT_ID = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d";

type User = ReturnType<typeof userEvent.setup>;
type Submit = AtlasApi["submitResearchRun"];

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((done) => {
    resolve = done;
  });
  return { promise, resolve };
}

function accepted(overrides: Partial<ResearchRequestView> = {}, replayed = false): SubmissionResult {
  return { outcome: "accepted", replayed, request: researchRequest(overrides) };
}

/** A submitResearchRun double that answers from a list, recording every call. */
function submitting(...answers: SubmissionResult[]) {
  const calls: { submission: ResearchRunSubmission; key: string }[] = [];
  const submit = vi.fn<Submit>((submission, key) => {
    calls.push({ submission, key });
    return Promise.resolve(answers[Math.min(calls.length, answers.length) - 1] ?? accepted());
  });
  return { submit, calls };
}

async function choose(user: User, row: SpecificationView) {
  const select = (await screen.findByLabelText("Specification")) as HTMLSelectElement;
  const option = [...select.options].find((candidate) =>
    candidate.textContent?.startsWith(`${row.specification_id} v${row.specification_version},`),
  );
  if (!option) throw new Error(`no option for ${row.specification_id}`);
  await user.selectOptions(select, option);
}

/** Choose a row and a role, then open the review. */
async function reviewed(user: User, row: SpecificationView = SPECIFICATIONS[1]!, role = "validation") {
  await choose(user, row);
  await user.selectOptions(screen.getByLabelText("Role"), role);
  await user.click(screen.getByRole("button", { name: "Review simulation run" }));
  return screen.getByRole("button", { name: "Submit simulation research run" });
}

function outcome(): HTMLElement {
  const element = document.querySelector("[data-outcome]");
  if (!(element instanceof HTMLElement)) throw new Error("no outcome shown");
  return element;
}

function requestPanel(): HTMLElement {
  return screen.getByRole("region", { name: "Simulation request" });
}

describe("Run Research - the page", () => {
  it("replaces the placeholder at /run-research", async () => {
    renderAt("/run-research");
    expect(await screen.findByRole("heading", { level: 1, name: "Run Research" })).toBeVisible();
    expect(
      screen.getByText("Simulation research only. Re-evaluates an accepted specification using stored market data."),
    ).toBeVisible();
    expect(screen.queryByText(/This page is not built yet/)).toBeNull();
    expect(await screen.findByLabelText("Specification")).toBeVisible();
  });

  it("keeps Logs a placeholder", async () => {
    renderAt("/logs");
    expect(await screen.findByRole("heading", { level: 1, name: "Logs" })).toBeVisible();
    expect(screen.getByText(/This page is not built yet/)).toBeVisible();
  });
});

describe("Run Research - specification discovery", () => {
  it("offers the accepted specifications with only their own fields", async () => {
    renderAt("/run-research");
    const select = (await screen.findByLabelText("Specification")) as HTMLSelectElement;
    expect([...select.options].map((option) => option.textContent)).toEqual([
      "Choose a specification",
      "spec-uuid-0002 v3, 4h, SOL/USDT",
      "spec-uuid-0001 v1, 1h, BTC/USDT ETH/USDT",
    ]);
  });

  it("shows the chosen row exactly as the backend sent it", async () => {
    const user = userEvent.setup();
    const odd = specification({
      specification_id: " Spec-Mixed_Case ",
      specification_version: 7,
      timeframe: "1M",
      symbols: ["eth/usdt", " BTC/USDT"],
    });
    renderAt("/run-research", fakeApi({ specifications: () => Promise.resolve(page([odd])) }));
    await choose(user, odd);
    const panel = requestPanel();
    expect(within(panel).getByText((_, element) => element?.tagName === "CODE" && element.textContent === " Spec-Mixed_Case ")).toBeInTheDocument();
    expect(within(panel).getByText("1M")).toBeVisible();
    expect(within(panel).getByText((_, element) => element?.tagName === "LI" && element.textContent === " BTC/USDT")).toBeInTheDocument();
  });

  it("submits the exact row chosen - id and version - even beside a same-id row", async () => {
    const user = userEvent.setup();
    const rows = [
      specification({ specification_id: " Spec-Mixed_Case ", specification_version: 2 }),
      specification({ specification_id: " Spec-Mixed_Case ", specification_version: 1 }),
      specification({ specification_id: "spec-mixed_case", specification_version: 2 }),
    ];
    const { submit, calls } = submitting(accepted());
    renderAt("/run-research", fakeApi({ specifications: () => Promise.resolve(page(rows)), submitResearchRun: submit }));
    await user.click(await reviewed(user, rows[1]!, "development"));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]!.submission).toEqual({
      specification_id: " Spec-Mixed_Case ",
      specification_version: 1,
      split_role: "development",
    });
    expect(Object.keys(calls[0]!.submission).sort()).toEqual(["specification_id", "specification_version", "split_role"]);
  });

  it("says when there is nothing to run", async () => {
    renderAt("/run-research", fakeApi({ specifications: () => Promise.resolve(page([])) }));
    expect(await screen.findByText(/No accepted specifications are stored/)).toBeVisible();
    expect(screen.getByRole("button", { name: "Review simulation run" })).toBeDisabled();
  });
});

describe("Run Research - role", () => {
  it("offers development and validation only - no held-out role", async () => {
    renderAt("/run-research");
    const select = (await screen.findByLabelText("Role")) as HTMLSelectElement;
    expect([...select.options].map((option) => option.value)).toEqual(["", "development", "validation"]);
    for (const option of document.querySelectorAll("option")) {
      expect(`${option.value} ${option.textContent}`).not.toMatch(/\btest\b|held.?out/i);
    }
  });

  it("changing the role keeps the chosen specification", async () => {
    const user = userEvent.setup();
    renderAt("/run-research");
    await choose(user, SPECIFICATIONS[0]!);
    await user.selectOptions(screen.getByLabelText("Role"), "development");
    await user.selectOptions(screen.getByLabelText("Role"), "validation");
    const select = screen.getByLabelText("Specification") as HTMLSelectElement;
    expect(select.selectedOptions[0]!.textContent).toBe("spec-uuid-0002 v3, 4h, SOL/USDT");
  });
});

describe("Run Research - review, then submit", () => {
  it("needs a specification and a role before review, and sends nothing until submit", async () => {
    const user = userEvent.setup();
    const { submit } = submitting(accepted());
    renderAt("/run-research", fakeApi({ submitResearchRun: submit }));
    const reviewButton = await screen.findByRole("button", { name: "Review simulation run" });
    expect(reviewButton).toBeDisabled();
    await choose(user, SPECIFICATIONS[1]!);
    expect(reviewButton).toBeDisabled();
    await user.selectOptions(screen.getByLabelText("Role"), "validation");
    expect(reviewButton).toBeEnabled();
    await user.click(reviewButton);

    const panel = requestPanel();
    for (const label of ["Specification ID", "Version", "Timeframe", "Symbols", "Role"]) {
      expect(within(panel).getByText(label)).toBeVisible();
    }
    expect(within(panel).getByText("spec-uuid-0001")).toBeVisible();
    expect(within(panel).getByText("validation")).toBeVisible();
    expect(within(panel).getByText(/Simulation research only\. This records a request/)).toBeVisible();
    expect(submit).not.toHaveBeenCalled();
    expect(screen.queryByLabelText("Specification")).toBeNull();
  });

  it("returns to editing with the choice kept, and nothing sent", async () => {
    const user = userEvent.setup();
    const { submit } = submitting();
    renderAt("/run-research", fakeApi({ submitResearchRun: submit }));
    await reviewed(user);
    await user.click(screen.getByRole("button", { name: "Edit request" }));
    const select = (await screen.findByLabelText("Specification")) as HTMLSelectElement;
    expect(select.selectedOptions[0]!.textContent).toBe("spec-uuid-0001 v1, 1h, BTC/USDT ETH/USDT");
    expect((screen.getByLabelText("Role") as HTMLSelectElement).value).toBe("validation");
    expect(submit).not.toHaveBeenCalled();
  });

  it("opens no browser dialog", async () => {
    const user = userEvent.setup();
    const confirm = vi.fn(() => true);
    const alert = vi.fn();
    vi.stubGlobal("confirm", confirm);
    vi.stubGlobal("alert", alert);
    renderAt("/run-research");
    await user.click(await reviewed(user));
    await waitFor(() => outcome());
    expect(confirm).not.toHaveBeenCalled();
    expect(alert).not.toHaveBeenCalled();
  });
});

describe("Run Research - the request key", () => {
  it("is a random UUID made once, at submit", async () => {
    const user = userEvent.setup();
    const randomUUID = vi.spyOn(crypto, "randomUUID");
    const { submit, calls } = submitting(accepted());
    renderAt("/run-research", fakeApi({ submitResearchRun: submit }));
    const button = await reviewed(user);
    expect(randomUUID).not.toHaveBeenCalled();
    await user.click(button);
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(randomUUID).toHaveBeenCalledTimes(1);
    expect(calls[0]!.key).toMatch(UUID);
    expect(calls[0]!.key).toBe(randomUUID.mock.results[0]!.value);
  });

  it("a double click sends one request", async () => {
    const user = userEvent.setup();
    const answer = deferred<SubmissionResult>();
    const submit = vi.fn<Submit>(() => answer.promise);
    renderAt("/run-research", fakeApi({ submitResearchRun: submit }));
    const button = await reviewed(user);
    // Both clicks land before React re-renders and disables the button.
    act(() => {
      button.click();
      button.click();
    });
    await user.dblClick(screen.getByRole("button", { name: "Submitting…" }));
    expect(submit).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("button", { name: "Submitting…" })).toBeDisabled();
    await act(async () => answer.resolve(accepted()));
    expect(submit).toHaveBeenCalledTimes(1);
  });

  it("a retry after an uncertain result sends the same key, and makes none", async () => {
    const user = userEvent.setup();
    const randomUUID = vi.spyOn(crypto, "randomUUID");
    const { submit, calls } = submitting(
      { outcome: "uncertain", requestId: null },
      { outcome: "uncertain", requestId: "req-2" },
      accepted({}, true),
    );
    renderAt("/run-research", fakeApi({ submitResearchRun: submit }));
    await user.click(await reviewed(user));
    expect(await screen.findByText(/Submission result is uncertain\. Retry uses the same request key\./)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Retry submission" }));
    await screen.findByText(/req-2/);
    await user.click(screen.getByRole("button", { name: "Retry submission" }));
    await waitFor(() => expect(outcome()).toHaveAttribute("data-outcome", "accepted"));
    expect(calls.map((call) => call.key)).toEqual([calls[0]!.key, calls[0]!.key, calls[0]!.key]);
    expect(calls.every((call) => JSON.stringify(call.submission) === JSON.stringify(calls[0]!.submission))).toBe(true);
    expect(randomUUID).toHaveBeenCalledTimes(1);
  });

  it.each([
    ["an accepted request", accepted(), "New request"],
    ["a refusal", { outcome: "refused", reason: "queue_full", pendingRunRequestId: null } as SubmissionResult, "Edit request"],
    ["an uncertain result", { outcome: "uncertain", requestId: null } as SubmissionResult, "Edit request"],
  ])("a new submission after %s gets a new key", async (_name, first, button) => {
    const user = userEvent.setup();
    const { submit, calls } = submitting(first, accepted());
    renderAt("/run-research", fakeApi({ submitResearchRun: submit }));
    await user.click(await reviewed(user));
    await waitFor(() => outcome());
    await user.click(screen.getByRole("button", { name: button }));
    await user.click(await reviewed(user));
    await waitFor(() => expect(calls).toHaveLength(2));
    expect(calls[1]!.key).toMatch(UUID);
    expect(calls[1]!.key).not.toBe(calls[0]!.key);
  });

  it("does not send again by itself after a refusal", async () => {
    const user = userEvent.setup();
    const { submit } = submitting({ outcome: "refused", reason: "invalid_request", pendingRunRequestId: null });
    renderAt("/run-research", fakeApi({ submitResearchRun: submit }));
    await user.click(await reviewed(user));
    await waitFor(() => expect(outcome()).toHaveAttribute("data-outcome", "refused"));
    await act(async () => new Promise((done) => setTimeout(done, 50)));
    expect(submit).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole("button", { name: "Retry submission" })).toBeNull();
  });
});

describe("Run Research - accepted is not succeeded", () => {
  it("a 202 queued answer says queued and that the scheduler service runs it", async () => {
    const user = userEvent.setup();
    renderAt("/run-research", fakeApi({ submitResearchRun: submitting(accepted({ status: "queued" })).submit }));
    await user.click(await reviewed(user));
    const shown = await waitFor(outcome);
    expect(shown).toHaveTextContent("Accepted and queued. It will run when the scheduler service processes it.");
    expect(shown.textContent).not.toMatch(/succeeded|success|complete/i);
    expect(shown.textContent).not.toMatch(/%|progress/i);
  });

  it.each(RUN_REQUEST_STATUSES.map((status) => [status]))("words the %s status as the backend reported it", async (status) => {
    const user = userEvent.setup();
    const attempt = status === "queued" ? null : ATTEMPT_ID;
    renderAt("/run-research", fakeApi({ submitResearchRun: submitting(accepted({ status, job_attempt_id: attempt })).submit }));
    await user.click(await reviewed(user));
    const shown = await waitFor(outcome);
    expect(shown).toHaveTextContent(STATUS_MESSAGE[status]);
    expect(shown.querySelector("[data-status]")).toHaveAttribute("data-status", status);
  });

  it("states each status exactly as the brief words it", () => {
    expect(STATUS_MESSAGE).toEqual({
      queued: "Accepted and queued. It will run when the scheduler service processes it.",
      running: "Accepted and running.",
      succeeded: "Research succeeded.",
      skipped: "Research finished with status: skipped.",
      failed: "Research finished with status: failed.",
    });
  });

  it("supports a 200 replay and says it was already recorded", async () => {
    const user = userEvent.setup();
    renderAt("/run-research", fakeApi({ submitResearchRun: submitting(accepted({ status: "running", job_attempt_id: ATTEMPT_ID }, true)).submit }));
    await user.click(await reviewed(user));
    const shown = await waitFor(outcome);
    expect(shown).toHaveTextContent("Accepted and running.");
    expect(shown).toHaveTextContent("This request was already recorded; this is its stored state.");
  });

  it("links an attempt to the Jobs page by its public id", async () => {
    const user = userEvent.setup();
    renderAt("/run-research", fakeApi({ submitResearchRun: submitting(accepted({ status: "running", job_attempt_id: ATTEMPT_ID })).submit }));
    await user.click(await reviewed(user));
    const shown = await waitFor(outcome);
    expect(within(shown).getByText(ATTEMPT_ID)).toBeVisible();
    const link = within(shown).getByRole("link", { name: "View Jobs" });
    expect(link).toHaveAttribute("href", "/jobs");
    await user.click(link);
    expect(await screen.findByRole("heading", { level: 1, name: "Jobs" })).toBeVisible();
  });

  it("never claims a report, a delivery or a message", async () => {
    const user = userEvent.setup();
    renderAt("/run-research", fakeApi({ submitResearchRun: submitting(accepted({ status: "succeeded", job_attempt_id: ATTEMPT_ID })).submit }));
    await user.click(await reviewed(user));
    await waitFor(outcome);
    const text = document.body.textContent ?? "";
    expect(text).not.toMatch(/report (generated|sent|built|created)|delivered|telegram|notif/i);
  });
});

describe("Run Research - refusals", () => {
  it.each(ACTION_REFUSAL_REASONS.map((reason) => [reason]))("shows %s in words, with nothing recorded", async (reason) => {
    const user = userEvent.setup();
    const { submit } = submitting({ outcome: "refused", reason, pendingRunRequestId: null });
    renderAt("/run-research", fakeApi({ submitResearchRun: submit }));
    await user.click(await reviewed(user));
    const shown = await waitFor(outcome);
    expect(shown).toHaveAttribute("data-outcome", "refused");
    expect(shown).toHaveAttribute("role", "alert");
    expect(shown).toHaveTextContent(`Request refused: ${REFUSAL_MESSAGE[reason]}`);
    expect(shown).toHaveTextContent("Nothing was recorded by this submission.");
    expect(within(shown).getByText(reason)).toBeVisible();
    expect(submit).toHaveBeenCalledTimes(1);
  });

  it("words actions_disabled and queue_full plainly", () => {
    expect(REFUSAL_MESSAGE.actions_disabled).toBe("New research run requests are turned off on this API.");
    expect(REFUSAL_MESSAGE.queue_full).toMatch(/limit of active research run requests is reached/);
  });

  it("names the pending request for run_already_pending", async () => {
    const user = userEvent.setup();
    const { submit } = submitting({ outcome: "refused", reason: "run_already_pending", pendingRunRequestId: PENDING_ID });
    renderAt("/run-research", fakeApi({ submitResearchRun: submit }));
    await user.click(await reviewed(user));
    const shown = await waitFor(outcome);
    expect(shown).toHaveTextContent("A request for this specification and role is already queued or running.");
    expect(within(shown).getByText(PENDING_ID)).toBeVisible();
  });
});

describe("Run Research - the persisted history", () => {
  it("lists recent requests from the backend on a fresh load, with no submission", async () => {
    renderAt("/run-research");
    const panel = await screen.findByRole("region", { name: "Recent research runs" });
    const table = await within(panel).findByRole("table");
    const rows = within(table).getAllByRole("row").slice(1);
    expect(rows).toHaveLength(2);
    expect(rows[0]).toHaveTextContent(RESEARCH_REQUESTS[0]!.run_request_id);
    expect(rows[0]).toHaveTextContent("queued");
    expect(rows[0]).toHaveTextContent("None yet");
    expect(rows[1]).toHaveTextContent("succeeded");
    expect(within(rows[1]!).getByText(ATTEMPT_ID)).toBeVisible();
    expect(within(rows[1]!).getByRole("link", { name: "View Jobs" })).toHaveAttribute("href", "/jobs");
    for (const header of ["Requested", "Specification ID", "Version", "Role", "Status", "Attempt", "Request ID"]) {
      expect(within(table).getByRole("columnheader", { name: header })).toBeVisible();
    }
  });

  it("re-reads the history after a submission, and a remount shows only stored truth", async () => {
    const user = userEvent.setup();
    let stored: ResearchRequestView[] = [];
    const created = researchRequest({ run_request_id: PENDING_ID, specification_id: "spec-uuid-0001" });
    const researchRequests = vi.fn(() => Promise.resolve(page(stored)));
    const api = fakeApi({
      researchRequests,
      submitResearchRun: () => {
        stored = [created];
        return Promise.resolve<SubmissionResult>({ outcome: "accepted", replayed: false, request: created });
      },
    });
    const view = renderAt("/run-research", api);
    expect(await screen.findByText("No research runs have been requested yet.")).toBeVisible();
    await user.click(await reviewed(user));
    await waitFor(outcome);
    const panel = screen.getByRole("region", { name: "Recent research runs" });
    expect(await within(panel).findByText(PENDING_ID)).toBeVisible();
    expect(researchRequests.mock.calls.length).toBeGreaterThanOrEqual(2);

    // A page refresh: React memory is gone, the backend still has the request.
    view.unmount();
    renderAt("/run-research", api);
    const fresh = await screen.findByRole("region", { name: "Recent research runs" });
    expect(await within(fresh).findByText(PENDING_ID)).toBeVisible();
    expect(document.querySelector("[data-outcome]")).toBeNull();
  });

  it("refreshes on request, with no timer", async () => {
    const user = userEvent.setup();
    const researchRequests = vi.fn(() => Promise.resolve(page(RESEARCH_REQUESTS)));
    renderAt("/run-research", fakeApi({ researchRequests }));
    await screen.findAllByText("View Jobs");
    expect(researchRequests).toHaveBeenCalledTimes(1);
    await user.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(researchRequests).toHaveBeenCalledTimes(2));
    await act(async () => new Promise((done) => setTimeout(done, 100)));
    expect(researchRequests).toHaveBeenCalledTimes(2);
  });

  it("has no timer anywhere in the application source", () => {
    for (const file of readSourceFiles({ includeTests: false })) {
      expect(file.text, file.path).not.toMatch(/setInterval|setTimeout|requestAnimationFrame|EventSource|WebSocket/);
    }
  });

  it("pages with the backend's cursor exactly, and back", async () => {
    const user = userEvent.setup();
    const cursors: (string | undefined)[] = [];
    const researchRequests = vi.fn((query: { cursor?: string }) => {
      cursors.push(query.cursor);
      return Promise.resolve(
        query.cursor === undefined
          ? page([researchRequest()], "opaque/+== cursor")
          : page([researchRequest({ run_request_id: PENDING_ID })]),
      );
    });
    renderAt("/run-research", fakeApi({ researchRequests }));
    const panel = await screen.findByRole("region", { name: "Recent research runs" });
    await within(panel).findByRole("table");
    await user.click(within(panel).getByRole("button", { name: "Next page" }));
    expect(await within(panel).findByText(PENDING_ID)).toBeVisible();
    expect(within(panel).getByText("Page 2")).toBeVisible();
    await user.click(within(panel).getByRole("button", { name: "Previous page" }));
    await within(panel).findByText(RESEARCH_REQUESTS[0]!.run_request_id);
    expect(cursors).toEqual([undefined, "opaque/+== cursor", undefined]);
  });

  it("a slow earlier load never overwrites a later refresh", async () => {
    const user = userEvent.setup();
    const first = deferred<Page<ResearchRequestView>>();
    const loads = [first.promise, Promise.resolve(page([researchRequest({ run_request_id: PENDING_ID })]))];
    let call = 0;
    renderAt("/run-research", fakeApi({ researchRequests: () => loads[call++] ?? Promise.resolve(page([])) }));
    await user.click(await screen.findByRole("button", { name: "Refresh" }));
    const panel = screen.getByRole("region", { name: "Recent research runs" });
    expect(await within(panel).findByText(PENDING_ID)).toBeVisible();
    await act(async () => first.resolve(page([researchRequest({ run_request_id: "stale-row-from-the-first-load" })])));
    expect(within(panel).queryByText("stale-row-from-the-first-load")).toBeNull();
    expect(within(panel).getByText(PENDING_ID)).toBeVisible();
  });
});

describe("Run Research - picker paging", () => {
  const PAGE_ONE = [specification({ specification_id: "spec-page-one", specification_version: 4 })];
  const PAGE_TWO = [specification({ specification_id: "spec-page-two", specification_version: 1 })];

  it("pages with the backend's cursor exactly and keeps the chosen row", async () => {
    const user = userEvent.setup();
    const cursors: (string | undefined)[] = [];
    const specifications = vi.fn((query: { cursor?: string }) => {
      cursors.push(query.cursor);
      return Promise.resolve(query.cursor === undefined ? page(PAGE_ONE, "c1 +/=") : page(PAGE_TWO));
    });
    const { submit, calls } = submitting(accepted());
    renderAt("/run-research", fakeApi({ specifications, submitResearchRun: submit }));
    await choose(user, PAGE_ONE[0]!);
    const picker = screen.getByRole("region", { name: "Accepted specifications" });
    await user.click(within(picker).getByRole("button", { name: "Next page" }));
    await within(picker).findByText(/spec-page-two v1/);
    const select = screen.getByLabelText("Specification") as HTMLSelectElement;
    // Paging changed the offered rows, not the selection.
    expect(select.value).toBe("selected");
    expect(select.selectedOptions[0]!.textContent).toBe("spec-page-one v4, 1h, BTC/USDT ETH/USDT");
    expect(within(requestPanel()).getByText("spec-page-one")).toBeVisible();
    await user.selectOptions(screen.getByLabelText("Role"), "development");
    await user.click(screen.getByRole("button", { name: "Review simulation run" }));
    await user.click(screen.getByRole("button", { name: "Submit simulation research run" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]!.submission).toEqual({
      specification_id: "spec-page-one",
      specification_version: 4,
      split_role: "development",
    });
    expect(cursors).toEqual([undefined, "c1 +/="]);
  });

  it("a slow page never overwrites the page moved to after it", async () => {
    const user = userEvent.setup();
    const pageTwo = deferred<Page<SpecificationView>>();
    const specifications = vi.fn((query: { cursor?: string }) =>
      query.cursor === undefined ? Promise.resolve(page(PAGE_ONE, "c1")) : pageTwo.promise,
    );
    renderAt("/run-research", fakeApi({ specifications }));
    const picker = await screen.findByRole("region", { name: "Accepted specifications" });
    await within(picker).findByText(/spec-page-one v4/);
    // A: page 2 is requested and held. B: the operator goes back to page 1, which answers first.
    await user.click(within(picker).getByRole("button", { name: "Next page" }));
    await user.click(within(picker).getByRole("button", { name: "Previous page" }));
    await within(picker).findByText(/spec-page-one v4/);
    expect(within(picker).getByText("Page 1")).toBeVisible();
    // A answers late.
    await act(async () => pageTwo.resolve(page(PAGE_TWO)));
    expect(within(picker).queryByText(/spec-page-two/)).toBeNull();
    expect(within(picker).getByText(/spec-page-one v4/)).toBeVisible();
    expect(within(picker).getByText("Page 1")).toBeVisible();
    expect(specifications).toHaveBeenCalledTimes(3);
  });
});

describe("Run Research - nothing hidden is ever shown", () => {
  function withSentinels<T>(value: T): T {
    return { ...value, ...SENTINEL_FIELDS } as T;
  }

  function expectNoSentinel() {
    const html = document.body.innerHTML;
    const text = document.body.textContent ?? "";
    for (const fragment of SENTINEL_TEXT) {
      expect(html, fragment).not.toContain(fragment);
      expect(text, fragment).not.toContain(fragment);
    }
    for (const element of document.body.querySelectorAll("*")) {
      for (const attribute of element.attributes) {
        for (const fragment of SENTINEL_TEXT) expect(attribute.value, attribute.name).not.toContain(fragment);
      }
    }
  }

  it("renders no extra field from the fake API's specifications, requests or answers", async () => {
    const user = userEvent.setup();
    const api = fakeApi({
      specifications: () => Promise.resolve(withSentinels(page(SPECIFICATIONS.map(withSentinels)))),
      researchRequests: () => Promise.resolve(withSentinels(page(RESEARCH_REQUESTS.map(withSentinels)))),
      submitResearchRun: () =>
        Promise.resolve(withSentinels({ outcome: "accepted", replayed: true, request: withSentinels(researchRequest()) } as SubmissionResult)),
    });
    renderAt("/run-research", api);
    await user.click(await reviewed(user));
    expectNoSentinel();
    await waitFor(outcome);
    await screen.findAllByText("View Jobs");
    expectNoSentinel();
  });

  /** The whole page over the real HTTP client, with every backend answer carrying sentinels. */
  function stubBackend(action: () => Response) {
    const calls: { method: string; path: string; init: RequestInit }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn((input: unknown, init: RequestInit) => {
        const path = String(input).split("?")[0]!;
        calls.push({ method: String(init.method), path, init });
        const json = (body: unknown, status = 200) =>
          Promise.resolve(new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } }));
        if (path === "/info") return json(INFO);
        if (path === "/research/specifications") return json(withSentinels(page(SPECIFICATIONS.map(withSentinels))));
        if (path === "/operations/research-requests") return json(withSentinels(page(RESEARCH_REQUESTS.map(withSentinels))));
        if (path === "/actions/research-runs") return Promise.resolve(action());
        return json({}, 404);
      }),
    );
    return calls;
  }

  const sentinelJson = (body: unknown, status: number) =>
    new Response(JSON.stringify({ ...(body as object), ...SENTINEL_FIELDS }), {
      status,
      headers: { "content-type": "application/json", "x-request-id": "req-safe-1" },
    });

  it.each([
    ["an accepted answer", () => sentinelJson(researchRequest({ status: "running", job_attempt_id: ATTEMPT_ID }), 202)],
    ["a refusal", () => sentinelJson({ reason: "run_already_pending", run_request_id: PENDING_ID }, 409)],
    ["a server error", () => sentinelJson({}, 500)],
  ])("over the real client, %s leaks nothing", async (_name, action) => {
    const user = userEvent.setup();
    const calls = stubBackend(action);
    renderAt("/run-research", createHttpApi());
    await user.click(await reviewed(user));
    await waitFor(outcome);
    await screen.findAllByText("View Jobs");
    expectNoSentinel();
    expect(calls.filter((call) => call.method !== "GET").map((call) => `${call.method} ${call.path}`)).toEqual([
      "POST /actions/research-runs",
    ]);
  });

  it("over the real client, sends the exact body and the same key on retry", async () => {
    const user = userEvent.setup();
    let answers = 0;
    const calls = stubBackend(() =>
      answers++ === 0 ? new Response("upstream unavailable", { status: 503 }) : sentinelJson(researchRequest(), 200),
    );
    renderAt("/run-research", createHttpApi());
    await user.click(await reviewed(user, SPECIFICATIONS[0]!, "development"));
    expect(await screen.findByText(/Submission result is uncertain\. Retry uses the same request key\./)).toBeVisible();
    await user.click(screen.getByRole("button", { name: "Retry submission" }));
    await waitFor(() => expect(outcome()).toHaveAttribute("data-outcome", "accepted"));

    const posts = calls.filter((call) => call.method === "POST");
    expect(posts).toHaveLength(2);
    const keys = posts.map((call) => (call.init.headers as Record<string, string>)["Idempotency-Key"]);
    expect(keys[0]).toMatch(UUID);
    expect(keys[1]).toBe(keys[0]);
    for (const post of posts) {
      expect(post.init.body).toBe('{"specification_id":"spec-uuid-0002","specification_version":3,"split_role":"development"}');
      expect(Object.keys(post.init.headers as object).sort()).toEqual(["Accept", "Content-Type", "Idempotency-Key"]);
    }
  });
});

describe("Run Research - only research controls, in every state", () => {
  const FORBIDDEN =
    /\b(buy|sell|trade|trading|leverage|margin|withdraw\w*|deposit\w*|wallet|order|orders|api[ _-]?key|secret|long|short|portfolio|recipient\w*|telegram|token|authori[sz]\w*|budget|override)\b/i;

  function checkControls() {
    expect(document.querySelector("form, input, textarea, [contenteditable]")).toBeNull();
    for (const role of ["button", "link", "combobox", "checkbox", "radio", "switch", "slider", "spinbutton"]) {
      for (const control of screen.queryAllByRole(role)) {
        const name = control.getAttribute("aria-label") ?? control.textContent ?? "";
        expect(name, `${role} "${name}"`).not.toMatch(FORBIDDEN);
      }
    }
    for (const option of document.querySelectorAll("option")) {
      expect(option.textContent ?? "").not.toMatch(FORBIDDEN);
    }
    expect((document.body.textContent ?? "").replace("Live trading supported", "")).not.toMatch(FORBIDDEN);
  }

  it.each([
    ["accepted", accepted({ status: "running", job_attempt_id: ATTEMPT_ID })],
    ["refused", { outcome: "refused", reason: "run_already_pending", pendingRunRequestId: PENDING_ID } as SubmissionResult],
    ["uncertain", { outcome: "uncertain", requestId: "req-1" } as SubmissionResult],
  ])("idle, review and %s", async (_name, answer) => {
    const user = userEvent.setup();
    renderAt("/run-research", fakeApi({ submitResearchRun: submitting(answer).submit }));
    await screen.findByLabelText("Specification");
    checkControls();
    const button = await reviewed(user);
    checkControls();
    await user.click(button);
    await waitFor(outcome);
    checkControls();
  });
});
