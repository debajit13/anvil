import { useLayoutEffect, useRef, useState, type ReactNode } from "react";

import { useReducedMotion } from "../hooks/motion";

const GONE_MS = 650;

interface Entry<T> {
  key: string;
  item: T;
  leaving: boolean;
}

function spring(name: string): { easing: string; duration: number } {
  const style = getComputedStyle(document.documentElement);
  const easing = style.getPropertyValue(`--${name}`).trim() || "ease-out";
  const duration = parseFloat(style.getPropertyValue(`--${name}-d`)) || 500;
  return { easing, duration };
}

export function LiveList<T>({ items, keyOf, render, className = "" }: {
  items: T[];
  keyOf: (item: T) => string;
  render: (item: T, index: number) => ReactNode;
  className?: string;
}) {
  const reduced = useReducedMotion();
  const [entries, setEntries] = useState<Entry<T>[]>(() =>
    items.map((item) => ({ key: keyOf(item), item, leaving: false })));
  const nodes = useRef(new Map<string, HTMLElement>());
  const places = useRef(new Map<string, DOMRect>());

  useLayoutEffect(() => {
    const present = new Set(items.map(keyOf));
    setEntries((before) => {
      const kept: Entry<T>[] = items.map((item) => ({ key: keyOf(item), item, leaving: false }));
      before.forEach((entry, index) => {
        if (present.has(entry.key)) return;
        kept.splice(Math.min(index, kept.length), 0, { ...entry, leaving: true });
      });
      return kept;
    });
  }, [items]);

  useLayoutEffect(() => {
    const leaving = entries.filter((e) => e.leaving).map((e) => e.key);
    const moved = new Map<string, DOMRect>();
    nodes.current.forEach((node, key) => moved.set(key, node.getBoundingClientRect()));
    if (!reduced && !document.hidden) {
      const { easing, duration } = spring("spatial-default");
      moved.forEach((now, key) => {
        const was = places.current.get(key);
        const node = nodes.current.get(key);
        if (!was || !node || leaving.includes(key)) return;
        const dy = was.top - now.top;
        if (Math.abs(dy) < 1) return;
        node.animate([{ translate: `0 ${dy}px` }, { translate: "0 0" }], { duration, easing });
      });
    }
    places.current = moved;
    if (!leaving.length) return undefined;
    const drop = setTimeout(() => {
      setEntries((now) => now.filter((e) => !leaving.includes(e.key)));
    }, reduced || document.hidden ? 0 : GONE_MS);
    return () => clearTimeout(drop);
  }, [entries, reduced]);

  let shown = 0;
  return (
    <div className={className}>
      {entries.map((entry) => {
        const index = entry.leaving ? -1 : shown++;
        return (
          <div key={entry.key} className="leaving" data-gone={entry.leaving}
            aria-hidden={entry.leaving || undefined}
            ref={(node) => {
              if (node) nodes.current.set(entry.key, node);
              else nodes.current.delete(entry.key);
            }}>
            <div>{render(entry.item, Math.max(index, 0))}</div>
          </div>
        );
      })}
    </div>
  );
}
