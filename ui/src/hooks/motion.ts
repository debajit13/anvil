import { useEffect, useRef, useState, type RefObject } from "react";

type Listener = (scrollY: number) => void;

const listeners = new Set<Listener>();
let frame = 0;
let lastY = -1;

function tick() {
  frame = 0;
  const y = window.scrollY;
  if (y === lastY) return;
  lastY = y;
  listeners.forEach((listener) => listener(y));
}

function schedule() {
  if (!frame) frame = requestAnimationFrame(tick);
}

export function useScrollMotion(listener: Listener, enabled = true): void {
  const latest = useRef(listener);
  latest.current = listener;
  useEffect(() => {
    if (!enabled) return undefined;
    const call: Listener = (y) => latest.current(y);
    listeners.add(call);
    if (listeners.size === 1) {
      window.addEventListener("scroll", schedule, { passive: true });
      window.addEventListener("resize", schedule, { passive: true });
    }
    lastY = -1;
    schedule();
    return () => {
      listeners.delete(call);
      if (listeners.size === 0) {
        window.removeEventListener("scroll", schedule);
        window.removeEventListener("resize", schedule);
      }
    };
  }, [enabled]);
}

const REDUCE = "(prefers-reduced-motion: reduce)";

export function useReducedMotion(): boolean {
  const [reduced, setReduced] = useState(() => matchMedia(REDUCE).matches);
  useEffect(() => {
    const query = matchMedia(REDUCE);
    const change = () => setReduced(query.matches);
    query.addEventListener("change", change);
    return () => query.removeEventListener("change", change);
  }, []);
  return reduced;
}

const WEIGHT_FROM = 200;
const WEIGHT_TO = 800;
const WEIGHT_OVER = 420;
const WEIGHT_STILL = 600;

export function useScrollWeight<T extends HTMLElement>(): RefObject<T | null> {
  const ref = useRef<T | null>(null);
  const reduced = useReducedMotion();
  useScrollMotion((y) => {
    const share = Math.min(1, Math.max(0, y / WEIGHT_OVER));
    const weight = Math.round(WEIGHT_FROM + share * (WEIGHT_TO - WEIGHT_FROM));
    ref.current?.style.setProperty("font-weight", `${weight}`);
  }, !reduced);
  useEffect(() => {
    if (reduced) ref.current?.style.setProperty("font-weight", `${WEIGHT_STILL}`);
  }, [reduced]);
  return ref;
}

const TINT_FROM = 40;
const TINT_TO = 85;
const TINT_OVER = 80;

export function useScrollTint<T extends HTMLElement>(): RefObject<T | null> {
  const ref = useRef<T | null>(null);
  useScrollMotion((y) => {
    const share = Math.min(1, Math.max(0, y / TINT_OVER));
    const node = ref.current;
    if (!node) return;
    node.style.setProperty("--tint", `${Math.round(TINT_FROM + share * (TINT_TO - TINT_FROM))}%`);
    node.dataset.scrolled = y > 0 ? "true" : "false";
  });
  return ref;
}

const STAGGER_MS = 70;
const STAGGERED = 6;
export const QUIET_PATCH = 10;

export function revealDelay(index: number, burst: number): string {
  if (burst > QUIET_PATCH || index >= STAGGERED) return "0ms";
  return `${index * STAGGER_MS}ms`;
}

export function useReveal<T extends HTMLElement>(index: number, burst: number): RefObject<T | null> {
  const ref = useRef<T | null>(null);
  const reduced = useReducedMotion();
  useEffect(() => {
    const node = ref.current;
    if (!node) return undefined;
    if (reduced || document.hidden) {
      node.dataset.rv = "in";
      return undefined;
    }
    node.style.setProperty("--rv-delay", revealDelay(index, burst));
    const start = requestAnimationFrame(() => {
      node.dataset.rv = "in";
    });
    return () => cancelAnimationFrame(start);
  }, []);
  return ref;
}
