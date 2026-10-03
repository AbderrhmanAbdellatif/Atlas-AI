import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { useCursorPages } from "../hooks/useCursorPages";

describe("useCursorPages", () => {
  it("holds issued cursors unchanged and walks back through them", () => {
    const { result } = renderHook(() => useCursorPages("all"));
    expect(result.current).toMatchObject({ cursor: undefined, pageNumber: 1, canGoBack: false });

    act(() => result.current.next("c1/+="));
    act(() => result.current.next("c2_-"));
    expect(result.current).toMatchObject({ cursor: "c2_-", pageNumber: 3, canGoBack: true });

    act(() => result.current.back());
    expect(result.current.cursor).toBe("c1/+=");
    act(() => result.current.back());
    expect(result.current).toMatchObject({ cursor: undefined, pageNumber: 1, canGoBack: false });
  });

  it("starts from the first page when the filters change", () => {
    const { result, rerender } = renderHook(({ scope }) => useCursorPages(scope), {
      initialProps: { scope: "FAILED" },
    });
    act(() => result.current.next("c1"));
    expect(result.current.pageNumber).toBe(2);

    rerender({ scope: "SKIPPED" });
    expect(result.current).toMatchObject({ cursor: undefined, pageNumber: 1 });
    act(() => result.current.next("c9"));
    expect(result.current.cursor).toBe("c9");

    rerender({ scope: "FAILED" });
    // The old trail belonged to other filters; it is not resurrected.
    expect(result.current).toMatchObject({ cursor: undefined, pageNumber: 1 });
  });

  it("P7S2C-01: A -> Next -> B -> A starts again at page 1 (B never paged)", () => {
    const { result, rerender } = renderHook(({ scope }) => useCursorPages(scope), {
      initialProps: { scope: "A" },
    });
    act(() => result.current.next("issued-under-A"));
    expect(result.current).toMatchObject({ cursor: "issued-under-A", pageNumber: 2 });

    rerender({ scope: "B" });
    expect(result.current).toMatchObject({ cursor: undefined, pageNumber: 1, canGoBack: false });

    rerender({ scope: "A" });
    // The cursor issued under A before is gone, not merely hidden while in B.
    expect(result.current).toMatchObject({ cursor: undefined, pageNumber: 1, canGoBack: false });
    act(() => result.current.back());
    expect(result.current.cursor).toBeUndefined();
  });

  it("P7S2C-01: A -> Next -> B -> Next -> A starts again at page 1", () => {
    const { result, rerender } = renderHook(({ scope }) => useCursorPages(scope), {
      initialProps: { scope: "A" },
    });
    act(() => result.current.next("a1"));
    rerender({ scope: "B" });
    act(() => result.current.next("b1"));
    expect(result.current).toMatchObject({ cursor: "b1", pageNumber: 2 });
    rerender({ scope: "A" });
    expect(result.current).toMatchObject({ cursor: undefined, pageNumber: 1, canGoBack: false });
    // Paging again under A uses only what is issued from now on.
    act(() => result.current.next("a2"));
    expect(result.current).toMatchObject({ cursor: "a2", pageNumber: 2 });
    act(() => result.current.back());
    expect(result.current).toMatchObject({ cursor: undefined, pageNumber: 1 });
  });

  it("can be reset", () => {
    const { result } = renderHook(() => useCursorPages("x"));
    act(() => result.current.next("c1"));
    act(() => result.current.reset());
    expect(result.current.cursor).toBeUndefined();
  });
});
