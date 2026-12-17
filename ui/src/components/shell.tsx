import { useState } from "react";

import type { Board } from "../api";
import { useBreakpoint, wide } from "../hooks/layout";
import { useScrollTint } from "../hooks/motion";
import { follow, href, type Page, type Place } from "../hooks/route";
import { Icon, LargeBadge, Modal, SmallBadge, Switch, ThemeToggle, useCommand } from "./common";

interface Destination {
  page: Page;
  label: string;
  icon: string;
  to: Place;
}

export const DESTINATIONS: Destination[] = [
  { page: "asks", label: "Asks", icon: "inbox", to: { page: "asks" } },
  { page: "workers", label: "Workers", icon: "terminal", to: { page: "workers" } },
  { page: "prs", label: "PRs", icon: "merge", to: { page: "prs", tab: "open" } },
  { page: "limits", label: "Limits", icon: "speed", to: { page: "limits" } },
  { page: "health", label: "Health", icon: "monitor_heart", to: { page: "health" } },
];

function badgeFor(page: Page, board: Board | null) {
  if (!board) return null;
  switch (page) {
    case "asks":
      return <LargeBadge count={board.badges.asks} />;
    case "workers":
      return <SmallBadge on={board.badges.workers_failed} />;
    case "prs":
      return <SmallBadge on={board.badges.prs_yours} />;
    case "health":
      return <SmallBadge on={board.badges.health_stale} />;
    default:
      return null;
  }
}

function badgeWords(page: Page, board: Board | null): string {
  if (!board) return "";
  if (page === "asks" && board.badges.asks) return `, ${board.badges.asks} open`;
  if (page === "workers" && board.badges.workers_failed) return ", a worker failed";
  if (page === "prs" && board.badges.prs_yours) return ", one waits on you";
  if (page === "health" && board.badges.health_stale) return ", a loop is stale";
  return "";
}

function NavItem({ item, current, board, vertical }: {
  item: Destination; current: Page; board: Board | null; vertical: boolean;
}) {
  const selected = item.page === current;
  return (
    <a href={href(item.to)} onClick={follow} data-selected={selected}
      aria-current={selected ? "page" : undefined}
      aria-label={`${item.label}${badgeWords(item.page, board)}`}
      className={`nav-item t-press flex min-h-12 text-on-srf-v ${vertical
        ? "flex-col items-center gap-1 pb-1 pt-3"
        : "items-center"}`}>
      <span className="indicator" data-selected={selected}>
        <Icon name={item.icon} filled={selected} />
        {!vertical && <span className="text-label-l font-bold">{item.label}</span>}
        <span className="absolute -right-1 -top-1">{badgeFor(item.page, board)}</span>
      </span>
      {vertical && (
        <span className={`text-label-m ${selected ? "font-bold" : ""}`}>{item.label}</span>
      )}
    </a>
  );
}

export function Navigation({ current, board }: { current: Page; board: Board | null }) {
  const size = useBreakpoint();
  if (size === "compact") {
    return (
      <nav aria-label="Destinations"
        className="fixed inset-x-0 bottom-0 z-30 grid h-20 grid-cols-5 bg-srf-2 px-2">
        {DESTINATIONS.map((item) => (
          <NavItem key={item.page} item={item} current={current} board={board} vertical />
        ))}
      </nav>
    );
  }
  const expanded = wide(size);
  return (
    <nav aria-label="Destinations"
      className={`fixed inset-y-0 left-0 z-30 flex flex-col gap-3 bg-srf-2 pt-6 ${expanded
        ? "rail-wide w-[240px] px-3" : "w-24 items-center"}`}>
      <div className={`mb-6 flex items-center gap-3 ${expanded ? "px-4" : ""}`}>
        <span aria-hidden="true" className="grid h-10 w-10 place-items-center bg-pri text-on-pri"
          style={{ clipPath: "var(--s-cookie9)" }}>
          <Icon name="hardware" />
        </span>
        {expanded && <span className="font-brand text-title-l font-bold text-on-srf">Anvil</span>}
      </div>
      {DESTINATIONS.map((item) => (
        <NavItem key={item.page} item={item} current={current} board={board} vertical={!expanded} />
      ))}
    </nav>
  );
}

export function railWidth(size: ReturnType<typeof useBreakpoint>): string {
  if (size === "compact") return "0px";
  return wide(size) ? "240px" : "96px";
}

export function TopBar({ eyebrow, title, board }: {
  eyebrow: string; title: string; board: Board | null;
}) {
  const tinted = useScrollTint<HTMLDivElement>();
  const size = useBreakpoint();
  const { run, busy } = useCommand();
  const [confirm, setConfirm] = useState(false);
  const running = board?.seats.filter((s) => s.chip !== "merged" && s.live !== "gone").length ?? 0;
  const mergeOn = board?.merge_on ?? false;
  return (
    <div className="sticky top-3 z-20 px-3 sm:px-6">
      <div ref={tinted}
        className="topbar flex h-16 items-center gap-3 rounded-full pl-6 pr-2">
        <div className="min-w-0 flex-1">
          <p className="eyebrow truncate text-[11px] text-on-srf-v">{eyebrow}</p>
          <p className="truncate font-brand text-title-m font-semibold text-on-srf">{title}</p>
        </div>
        <label className="flex items-center gap-2 text-label-l text-on-srf-v">
          {size !== "compact" && <span>Merging</span>}
          <Switch checked={mergeOn} label="Merging on" disabled={!board || busy !== null}
            onChange={(next) => void run(next ? "merge.on" : "merge.off", {})} />
        </label>
        <ThemeToggle />
        <button type="button" className="btn btn-danger t-press" disabled={!running}
          onClick={() => setConfirm(true)}>
          <Icon name="stop_circle" />
          {size !== "compact" && <span>Stop all</span>}
          {size === "compact" && <span className="sr-only">Stop all</span>}
        </button>
      </div>
      <Modal open={confirm} onClose={() => setConfirm(false)} title="Stop every worker?"
        actions={<>
          <button type="button" className="btn btn-text t-press" data-autofocus
            onClick={() => setConfirm(false)}>Cancel</button>
          <button type="button" className="btn btn-danger t-press" onClick={() => {
            setConfirm(false);
            void run("stop.all", { merge_off: true });
          }}>Stop {running} {running === 1 ? "worker" : "workers"}</button>
        </>}>
        Each worker's terminal closes. Their checkouts and jobs stay, so `anvil reconcile --apply`
        can resume them. Merging turns off too.
      </Modal>
    </div>
  );
}
