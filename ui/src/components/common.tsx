import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";

import { CommandFailed, command, newKey, type Chip, type CommandResult } from "../api";
import { useBreakpoint } from "../hooks/layout";
import { useReducedMotion, useScrollWeight } from "../hooks/motion";

export function Icon({ name, filled = false, className = "" }: {
  name: string; filled?: boolean; className?: string;
}) {
  return (
    <span aria-hidden="true"
      className={`material-symbols-rounded ${filled ? "icon-filled" : ""} ${className}`}>
      {name}
    </span>
  );
}

const SHAPES = ["cookie9", "cookie6", "clover4", "sunny", "pentagon", "arch", "circle"] as const;
const LOADER_STEP_MS = 650;
const LOADER_TURN = 140;
const LOADER_DELAY_MS = 200;

export function ShapeLoader({ small = false, label = "Loading" }: {
  small?: boolean; label?: string;
}) {
  const reduced = useReducedMotion();
  const [step, setStep] = useState(0);
  const [shown, setShown] = useState(false);
  useEffect(() => {
    const appear = setTimeout(() => setShown(true), LOADER_DELAY_MS);
    return () => clearTimeout(appear);
  }, []);
  useEffect(() => {
    if (reduced || !shown) return undefined;
    const timer = setInterval(() => setStep((n) => n + 1), LOADER_STEP_MS);
    return () => clearInterval(timer);
  }, [reduced, shown]);
  const shape = SHAPES[step % SHAPES.length] ?? "circle";
  return (
    <span role="progressbar" aria-label={label}
      className={`shape-loader ${small ? "small" : ""}`}
      style={{ visibility: shown ? "visible" : "hidden" }}>
      <span style={{ clipPath: `var(--s-${shape})`, rotate: `${step * LOADER_TURN}deg` }} />
    </span>
  );
}

const CHIP_TEXT: Record<Chip, string> = {
  working: "working", needs_you: "needs you", failed: "failed", idle: "idle",
  parked: "parked", merged: "merged",
};

const CHIP_ICON: Record<Chip, string> = {
  working: "progress_activity", needs_you: "front_hand", failed: "error", idle: "pause_circle",
  parked: "local_parking", merged: "merge",
};

export function StateChip({ chip }: { chip: Chip }) {
  return (
    <span className={`chip chip-${chip}`}>
      <Icon name={CHIP_ICON[chip]} className="text-[18px]" />
      {CHIP_TEXT[chip]}
    </span>
  );
}

const AVATAR_SHAPES = ["cookie9", "cookie6", "clover4", "sunny", "pentagon", "arch"] as const;

function hash(text: string): number {
  let value = 0;
  for (const char of text) value = (value * 31 + char.charCodeAt(0)) >>> 0;
  return value;
}

export function Avatar({ label, chip, size = 48 }: { label: string; chip: Chip; size?: number }) {
  const shape = chip === "merged" ? "circle" : AVATAR_SHAPES[hash(label) % AVATAR_SHAPES.length];
  const fill = chip === "failed" ? "var(--err-c)" : chip === "needs_you" ? "var(--ter-c)" : undefined;
  return (
    <span aria-hidden="true" className="avatar"
      style={{ clipPath: `var(--s-${shape})`, width: size, height: size, background: fill }}>
      <Icon name="construction" className={size > 48 ? "text-[32px]" : "text-[22px]"} />
    </span>
  );
}

export function LargeBadge({ count }: { count: number }) {
  if (count <= 0) return null;
  return <span className="badge-large" aria-hidden="true">{count > 99 ? "99+" : count}</span>;
}

export function SmallBadge({ on }: { on: boolean }) {
  return on ? <span className="badge-small" aria-hidden="true" /> : null;
}

export function Switch({ checked, label, onChange, disabled = false }: {
  checked: boolean; label: string; onChange: (next: boolean) => void; disabled?: boolean;
}) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label}
      disabled={disabled} className="switch" onClick={() => onChange(!checked)} />
  );
}

export function ThemeToggle() {
  const [dark, setDark] = useState(() => document.documentElement.classList.contains("dark"));
  const flip = () => {
    const next = !dark;
    document.documentElement.classList.toggle("dark", next);
    try {
      localStorage.setItem("theme", next ? "dark" : "light");
    } catch {
      return;
    } finally {
      setDark(next);
      const bar = getComputedStyle(document.documentElement).getPropertyValue("--srf").trim();
      document.querySelector('meta[name="theme-color"]')?.setAttribute("content", bar);
    }
  };
  return (
    <button type="button" role="switch" aria-checked={dark} aria-label="Dark theme"
      className="theme-toggle t-press" onClick={flip}>
      <span className="star" style={{ top: 10, left: 14 }} />
      <span className="star" style={{ top: 26, left: 22 }} />
      <span className="knob" />
      <span className="disc" />
    </button>
  );
}

export function PageHeader({ eyebrow, title, children }: {
  eyebrow: string; title: string; children?: ReactNode;
}) {
  const weighted = useScrollWeight<HTMLHeadingElement>();
  return (
    <header className="flex flex-wrap items-end justify-between gap-4 pb-6 pt-2">
      <div>
        <p className="eyebrow text-on-srf-v">{eyebrow}</p>
        <h1 ref={weighted} className="font-brand text-display-s text-on-srf">{title}</h1>
      </div>
      {children}
    </header>
  );
}

const FOCUSABLE = "button:not([disabled]), [href], input, textarea, select, [tabindex]:not([tabindex='-1'])";
const CLOSE_MS = 650;

export function Modal({ open, onClose, title, children, actions }: {
  open: boolean; onClose: () => void; title: string; children: ReactNode; actions: ReactNode;
}) {
  const size = useBreakpoint();
  const panel = useRef<HTMLDivElement>(null);
  const [mounted, setMounted] = useState(open);
  const [shown, setShown] = useState(false);
  const opener = useRef<Element | null>(null);

  useEffect(() => {
    if (open) {
      if (!opener.current) opener.current = document.activeElement;
      setMounted(true);
      let frame = requestAnimationFrame(() => {
        frame = requestAnimationFrame(() => setShown(true));
      });
      return () => cancelAnimationFrame(frame);
    }
    setShown(false);
    const back = opener.current;
    opener.current = null;
    const restore = requestAnimationFrame(() => {
      if (back instanceof HTMLElement) back.focus();
    });
    const leave = setTimeout(() => setMounted(false), CLOSE_MS);
    return () => {
      cancelAnimationFrame(restore);
      clearTimeout(leave);
    };
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [open, onClose]);

  useEffect(() => {
    if (!shown) return;
    const first = panel.current?.querySelector<HTMLElement>("[data-autofocus]") ??
      panel.current?.querySelector<HTMLElement>(FOCUSABLE);
    first?.focus();
  }, [shown]);

  if (!mounted) return null;
  const sheet = size === "compact";
  const trap = (event: React.KeyboardEvent) => {
    if (event.key !== "Tab" || !panel.current) return;
    const items = [...panel.current.querySelectorAll<HTMLElement>(FOCUSABLE)];
    const first = items[0];
    const last = items[items.length - 1];
    if (!first || !last) return;
    if (event.shiftKey && document.activeElement === first) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && document.activeElement === last) {
      event.preventDefault();
      first.focus();
    }
  };
  return createPortal(
    <div className={`fixed inset-0 z-50 flex ${sheet ? "items-end" : "items-center justify-center p-6"}`}
      onKeyDown={trap}>
      <div className="scrim absolute inset-0" data-open={shown} onClick={onClose} />
      <div ref={panel} role="dialog" aria-modal="true" aria-label={title} data-open={shown}
        className={sheet
          ? "sheet relative max-h-[90vh] w-full overflow-auto rounded-t-xl bg-srf-1 px-4 pb-6 pt-3"
          : "dialog relative w-full max-w-[560px] overflow-auto rounded-xl bg-srf-3 p-6"}>
        {sheet && <div className="mx-auto mb-4 h-1 w-8 rounded-full bg-on-srf-v" aria-hidden="true" />}
        <h2 className="mb-4 font-brand text-headline-s text-on-srf">{title}</h2>
        <div className="text-body-m text-on-srf-v">{children}</div>
        <div className="mt-6 flex flex-wrap justify-end gap-2">{actions}</div>
      </div>
    </div>,
    document.body,
  );
}

interface Snack {
  id: number;
  message: string;
  action?: { label: string; run: () => void };
}

interface SnackApi {
  show: (message: string, action?: Snack["action"]) => void;
}

const SnackContext = createContext<SnackApi>({ show: () => undefined });
const SNACK_MS = 4000;
const SNACK_ACTION_MS = 8000;

export function SnackbarHost({ children }: { children: ReactNode }) {
  const [snack, setSnack] = useState<Snack | null>(null);
  const [shown, setShown] = useState(false);
  const counter = useRef(0);
  const show = useCallback((message: string, action?: Snack["action"]) => {
    counter.current += 1;
    setSnack({ id: counter.current, message, action });
    setShown(true);
  }, []);
  useEffect(() => {
    if (!snack) return undefined;
    const hide = setTimeout(() => setShown(false), snack.action ? SNACK_ACTION_MS : SNACK_MS);
    return () => clearTimeout(hide);
  }, [snack]);
  return (
    <SnackContext.Provider value={{ show }}>
      {children}
      <div className="pointer-events-none fixed inset-x-0 bottom-20 z-40 flex justify-center px-4 sm:bottom-6">
        <div role="status" aria-live="polite" data-open={shown}
          className="snackbar pointer-events-auto flex min-h-12 max-w-[600px] items-center gap-2 rounded-xs py-1 pl-4 pr-2 text-body-m">
          <span className="py-2">{snack?.message}</span>
          {snack?.action && (
            <button type="button" className="btn btn-text t-press" onClick={() => {
              setShown(false);
              snack.action?.run();
            }}>{snack.action.label}</button>
          )}
        </div>
      </div>
    </SnackContext.Provider>
  );
}

export function useSnack(): SnackApi {
  return useContext(SnackContext);
}

export function useCommand() {
  const { show } = useSnack();
  const [busy, setBusy] = useState<string | null>(null);
  const run = useCallback(async function attempt(
    name: string, args: Record<string, unknown>, key: string = newKey(),
  ): Promise<CommandResult | null> {
    setBusy(name);
    try {
      const done = await command(name, args, key);
      show(done.message);
      return done;
    } catch (failure) {
      const replied = failure instanceof CommandFailed;
      console.error("anvil command failed", name, replied ? failure.problem : failure);
      const again = replied ? newKey() : key;
      show(replied ? failure.problem.detail || failure.problem.title : "Could not reach anvild", {
        label: "Retry", run: () => void attempt(name, args, again),
      });
      return null;
    } finally {
      setBusy(null);
    }
  }, [show]);
  return { run, busy };
}

export function relative(stamp: string | null, now: string): string {
  if (!stamp) return "never";
  const seconds = Math.max(0, (Date.parse(now) - Date.parse(stamp)) / 1000);
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.round(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} h ago`;
  return `${Math.round(seconds / 86400)} d ago`;
}

export function until(stamp: string, now: string): string {
  const minutes = Math.max(0, (Date.parse(stamp) - Date.parse(now)) / 60000);
  if (minutes < 1) return "now";
  if (minutes < 60) return `in ${Math.round(minutes)} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `in ${hours} h`;
  const days = Math.floor(hours / 24);
  const rest = hours % 24;
  return rest ? `in ${days} d ${rest} h` : `in ${days} d`;
}

export function clock(stamp: string): string {
  return new Date(stamp).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}
