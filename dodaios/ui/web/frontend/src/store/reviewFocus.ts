import { useLayoutEffect } from "react";
import { create } from "zustand";

/** A review points at a conversation without opening it or marking it read. */
export interface ReviewFocus {
  id: string;
  thread?: string;
  title: string;
  agent: string;
  label: string;
}

export const useReviewFocus = create<{ current: ReviewFocus | null }>(() => ({ current: null }));

export function usePublishReviewFocus(target: ReviewFocus | null) {
  const { id, thread, title, agent, label } = target ?? {};
  useLayoutEffect(() => {
    if (!id) return;
    const current = { id, thread, title: title ?? "", agent: agent ?? "", label: label ?? "" };
    useReviewFocus.setState({ current });
    return () => {
      if (useReviewFocus.getState().current === current) useReviewFocus.setState({ current: null });
    };
  }, [id, thread, title, agent, label]);
}
