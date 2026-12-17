import { useEffect, useRef, useState } from "react";

import { fetchBoard, stream, type Board } from "../api";

export type Link = "loading" | "live" | "reconnecting" | "signed-out";

export interface Live {
  board: Board | null;
  link: Link;
  burst: number;
  freshMerges: ReadonlySet<string>;
  announcement: string;
}

const SEEN_KEY = "anvil.seen-merges";
const SEEN_KEPT = 200;

function seenMerges(): Set<string> {
  try {
    return new Set(JSON.parse(sessionStorage.getItem(SEEN_KEY) ?? "[]") as string[]);
  } catch {
    return new Set();
  }
}

function rememberMerges(seen: Set<string>): void {
  try {
    sessionStorage.setItem(SEEN_KEY, JSON.stringify([...seen].slice(-SEEN_KEPT)));
  } catch {
    return;
  }
}

function notify(title: string, body: string): void {
  if (!("Notification" in window) || Notification.permission !== "granted") return;
  new Notification(title, { body, tag: `anvil-${body}` });
}

function arrivals(before: Board | null, next: Board): number {
  if (!before) return next.seats.length + next.asks.length;
  const seats = new Set(before.seats.map((s) => s.uuid));
  const asks = new Set(before.asks.map((a) => a.id));
  return next.seats.filter((s) => !seats.has(s.uuid)).length +
    next.asks.filter((a) => !asks.has(a.id)).length;
}

export function useLiveBoard(): Live {
  const [live, setLive] = useState<Live>({
    board: null, link: "loading", burst: 0, freshMerges: new Set(), announcement: "",
  });
  const previous = useRef<Board | null>(null);
  const seen = useRef(seenMerges());

  useEffect(() => {
    const take = (next: Board) => {
      const before = previous.current;
      const oldAsks = new Set(before?.asks.map((a) => a.id) ?? []);
      const newAsks = before ? next.asks.filter((a) => !oldAsks.has(a.id)) : [];
      const fresh = new Set<string>();
      for (const merged of next.merged_today) {
        if (seen.current.has(merged.url)) continue;
        if (before) fresh.add(merged.url);
        seen.current.add(merged.url);
      }
      rememberMerges(seen.current);
      newAsks.forEach((ask) => notify("New ask", ask.title));
      const burst = arrivals(before, next);
      previous.current = next;
      setLive((state) => ({
        board: next,
        link: "live",
        burst,
        freshMerges: fresh.size ? fresh : state.freshMerges,
        announcement: newAsks.length
          ? `New ask: ${newAsks.map((a) => a.title).join("; ")}`
          : state.announcement,
      }));
    };
    fetchBoard()
      .then(take)
      .catch(() => setLive((state) => ({ ...state, link: "signed-out" })));
    return stream({
      onBoard: take,
      onState: (link) => setLive((state) => ({ ...state, link })),
    });
  }, []);

  return live;
}
