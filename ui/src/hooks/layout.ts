import { useEffect, useState } from "react";

export type Breakpoint = "compact" | "medium" | "expanded" | "large" | "xl";

function measure(width: number): Breakpoint {
  if (width < 600) return "compact";
  if (width < 840) return "medium";
  if (width < 1200) return "expanded";
  if (width < 1600) return "large";
  return "xl";
}

export function useBreakpoint(): Breakpoint {
  const [size, setSize] = useState(() => measure(window.innerWidth));
  useEffect(() => {
    const change = () => setSize(measure(window.innerWidth));
    window.addEventListener("resize", change, { passive: true });
    return () => window.removeEventListener("resize", change);
  }, []);
  return size;
}

export function wide(size: Breakpoint): boolean {
  return size === "large" || size === "xl";
}

export function splitPanes(size: Breakpoint): boolean {
  return size !== "compact" && size !== "medium";
}
