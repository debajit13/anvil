import { useEffect, useRef, useState } from "react";

import { fetchTerminal, type Board, type Seat, type Terminal } from "../api";
import {
  Avatar, Icon, Modal, PageHeader, ShapeLoader, StateChip, useCommand, useSnack,
} from "../components/common";
import { LiveList } from "../components/lists";
import { splitPanes, useBreakpoint, wide } from "../hooks/layout";
import { useReveal } from "../hooks/motion";
import { follow, href } from "../hooks/route";

const TERMINAL_POLL_MS = 2000;

function prNumber(url: string | null): string | null {
  const match = url?.match(/\/pull\/(\d+)/);
  return match ? `#${match[1]}` : null;
}

function liveWords(seat: Seat): string {
  if (seat.chip === "merged") return "merged; the steward reaps it";
  if (seat.paused) return "paused";
  switch (seat.live) {
    case "busy": return "busy";
    case "waiting": return "waiting on a dialog";
    case "idle": return "idle at the prompt";
    case "gone": return "terminal gone";
    default: return seat.live ?? "starting";
  }
}

function WorkerCard({ seat, index, burst, selected, fresh }: {
  seat: Seat; index: number; burst: number; selected: boolean; fresh: boolean;
}) {
  const revealed = useReveal<HTMLAnchorElement>(index, burst);
  const pr = prNumber(seat.pr_url);
  return (
    <a ref={revealed} data-rv href={href({ page: "workers", label: seat.label })} onClick={follow}
      aria-current={selected ? "true" : undefined}
      data-hero={fresh ? "merged" : undefined}
      className={`t-lift flex items-start gap-4 p-4 ${selected ? "bg-sec-c text-on-sec-c" : "bg-srf-2"} ${fresh ? "hero-merged" : ""}`}>
      <Avatar label={seat.label} chip={seat.chip} />
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <span className={`font-brand text-title-l ${selected ? "font-bold" : ""}`}>{seat.label}</span>
          <StateChip chip={seat.chip} />
        </div>
        <p className="mt-1 truncate text-body-m">
          {[seat.ticket, seat.repo, pr].filter(Boolean).join(" · ") || "no ticket"}
        </p>
        <p className="truncate text-body-m">{liveWords(seat)}{seat.note ? ` — ${seat.note}` : ""}</p>
        <p className="mt-1 text-label-m">{seat.model}{seat.account ? ` · ${seat.account}` : ""}</p>
      </div>
    </a>
  );
}

function TerminalView({ seat }: { seat: Seat }) {
  const [shot, setShot] = useState<Terminal | null>(null);
  const [failed, setFailed] = useState(false);
  const box = useRef<HTMLPreElement>(null);
  const { show } = useSnack();
  useEffect(() => {
    let stopped = false;
    const load = () => fetchTerminal(seat.label)
      .then((next) => {
        if (!stopped) {
          setShot(next);
          setFailed(false);
        }
      })
      .catch(() => setFailed(true));
    void load();
    const timer = setInterval(() => {
      if (!document.hidden) void load();
    }, TERMINAL_POLL_MS);
    return () => {
      stopped = true;
      clearInterval(timer);
    };
  }, [seat.label]);
  useEffect(() => {
    const node = box.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [shot?.text]);
  return (
    <section aria-label={`${seat.label} terminal`} className="flex flex-col gap-2">
      <div className="flex items-center justify-between">
        <h3 className="font-brand text-title-m text-on-srf">Terminal (read only)</h3>
        <button type="button" className="icon-btn t-press" aria-label="Copy attach command"
          disabled={!shot} onClick={() => {
            if (!shot) return;
            void navigator.clipboard.writeText(shot.attach).then(() => show("Attach command copied"));
          }}>
          <Icon name="content_copy" />
        </button>
      </div>
      {shot === null && !failed ? <ShapeLoader label="Loading terminal" /> : (
        <pre ref={box} tabIndex={0} className="terminal h-[420px] rounded-sm p-3">
          {failed && !shot ? "The terminal could not be read." : shot?.text || "(empty screen)"}
        </pre>
      )}
    </section>
  );
}

function SendDialog({ seat, open, onClose }: { seat: Seat; open: boolean; onClose: () => void }) {
  const [text, setText] = useState("");
  const { run, busy } = useCommand();
  return (
    <Modal open={open} onClose={onClose} title={`Message ${seat.label}`}
      actions={<>
        <button type="button" className="btn btn-text t-press" onClick={onClose}>Cancel</button>
        <button type="button" className="btn btn-filled t-press" disabled={!text.trim() || busy !== null}
          onClick={() => void run("seat.send", { seat: seat.label, text }).then((done) => {
            if (done) {
              setText("");
              onClose();
            }
          })}>
          <Icon name="send" /> Send
        </button>
      </>}>
      <label className="flex flex-col gap-1 text-label-l">
        <span>It is typed in when {seat.label} is next idle.</span>
        <textarea data-autofocus className="field text-body-l" rows={4} value={text}
          onChange={(event) => setText(event.target.value)} />
      </label>
    </Modal>
  );
}

function WorkerDetail({ seat }: { seat: Seat }) {
  const { run, busy } = useCommand();
  const [sending, setSending] = useState(false);
  const [killing, setKilling] = useState(false);
  const pr = prNumber(seat.pr_url);
  const paused = seat.paused;
  return (
    <section aria-label={`${seat.label} detail`} className="flex flex-col gap-6">
      <header className="flex items-start gap-4">
        <Avatar label={seat.label} chip={seat.chip} size={64} />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-3">
            <h2 className="font-brand text-headline-m font-bold text-on-srf">{seat.label}</h2>
            <StateChip chip={seat.chip} />
          </div>
          <p className="text-body-m text-on-srf-v">
            {seat.model}{seat.effort ? ` (${seat.effort})` : ""}{seat.account ? ` · ${seat.account}` : ""}
            {seat.branch ? ` · ${seat.branch}` : ""}
          </p>
          {seat.pr_url && (
            <a className="link text-body-m" href={seat.pr_url} target="_blank" rel="noreferrer">
              Pull request {pr}
            </a>
          )}
        </div>
      </header>
      <div className="flex flex-wrap gap-2">
        <button type="button" className="btn btn-tonal t-press" onClick={() => setSending(true)}>
          <Icon name="chat" /> Send
        </button>
        <button type="button" className="btn btn-tonal t-press" disabled={busy !== null}
          onClick={() => void run(paused ? "seat.resume" : "seat.pause", { seat: seat.label })}>
          <Icon name={paused ? "play_arrow" : "pause"} /> {paused ? "Resume" : "Pause"}
        </button>
        <button type="button" className="btn btn-text btn-danger-text t-press"
          onClick={() => setKilling(true)}>
          <Icon name="cancel" /> Kill
        </button>
      </div>
      <div>
        <h3 className="font-brand text-title-m text-on-srf">Last words</h3>
        <p className="text-body-l text-on-srf-v">{seat.note || liveWords(seat)}</p>
      </div>
      <TerminalView seat={seat} />
      <SendDialog seat={seat} open={sending} onClose={() => setSending(false)} />
      <Modal open={killing} onClose={() => setKilling(false)} title={`Stop ${seat.label}?`}
        actions={<>
          <button type="button" className="btn btn-text t-press" data-autofocus
            onClick={() => setKilling(false)}>Cancel</button>
          <button type="button" className="btn btn-danger t-press" onClick={() => {
            setKilling(false);
            void run("seat.kill", { seat: seat.label });
          }}>Stop {seat.label}</button>
        </>}>
        Its terminal closes; its checkout and job stay, so it can be resumed.
      </Modal>
    </section>
  );
}

export function WorkersPage({ board, burst, label, fresh }: {
  board: Board; burst: number; label?: string; fresh: ReadonlySet<string>;
}) {
  const size = useBreakpoint();
  const split = splitPanes(size);
  const seats = board.seats;
  const chosen = seats.find((s) => s.label === label);
  if (label && !split) {
    return (
      <div>
        <a href="/workers" onClick={follow} className="btn btn-text t-press mb-4">
          <Icon name="arrow_back" /> Workers
        </a>
        {chosen ? <WorkerDetail seat={chosen} /> : <p>No worker named {label}.</p>}
      </div>
    );
  }
  const list = (
    <LiveList className={split ? "flex flex-col" : "grid gap-3 sm:grid-cols-2"} items={seats}
      keyOf={(seat) => seat.uuid}
      render={(seat, index) => (
        <div className={split ? "pb-3" : ""}>
          <WorkerCard seat={seat} index={index} burst={burst} selected={seat.label === label}
            fresh={!!seat.pr_url && fresh.has(seat.pr_url)} />
        </div>
      )} />
  );
  return (
    <div>
      <PageHeader eyebrow={`${seats.length} in the fleet`} title="Workers" />
      {seats.length === 0 && (
        <p className="text-body-l text-on-srf-v">No workers. The coordinator spawns them with `anvil spawn`.</p>
      )}
      {split && seats.length > 0 ? (
        <div className="flex gap-6">
          <div className="flex-none" style={{ width: wide(size) ? 412 : 360 }}>{list}</div>
          <div className="min-w-0 flex-1 rounded-lg-inc bg-srf-1 p-6">
            {chosen ? <WorkerDetail seat={chosen} /> : (
              <p className="text-body-l text-on-srf-v">Pick a worker to see its terminal.</p>
            )}
          </div>
        </div>
      ) : list}
    </div>
  );
}
