export type Chip = "working" | "needs_you" | "failed" | "idle" | "parked" | "merged";

export interface Seat {
  uuid: string;
  label: string;
  ticket: string | null;
  repo: string | null;
  branch: string | null;
  state: string;
  chip: Chip;
  live: string | null;
  paused: boolean;
  pr_url: string | null;
  model: string;
  effort: string;
  account: string | null;
  note: string | null;
  messages: number;
  started_at: string | null;
  completed_at: string | null;
}

export interface Ask {
  id: number;
  title: string;
  why: string;
  body: string;
  details: string;
  options: string[];
  recommended: number | null;
  links: string[];
  importance: number;
  urgency: number;
  status: string;
  seat: string | null;
  seat_label: string | null;
  ticket: string | null;
  source: string;
  created_at: string;
  answer: string | null;
}

export type Turn = "you" | "worker" | "ci" | "anvil" | "done";

export interface Pull {
  url: string;
  repo: string;
  number: number;
  title: string;
  state: string;
  draft: boolean;
  head: string;
  author: string;
  base: string;
  checks: { passed: number; failed: number; pending: number };
  review: { round: number; verdict: string; error: string | null } | null;
  unmet: string[];
  held: string | null;
  turn: Turn;
  threads: number;
  issues: number[];
}

export interface Merged {
  url: string;
  head: string;
  at: string;
  by: string;
  title: string;
  repo: string;
  number: number | null;
}

export interface Heartbeat {
  loop: string;
  at: string;
  ok: boolean;
  error: string | null;
  failures: number;
  ticks: number;
  age: number;
  stale: boolean;
}

export interface BoardEvent {
  id: number;
  ts: string;
  kind: string;
  key: string;
  text: string;
  verdict: string;
}

export interface Performance {
  cores: number;
  slots: number;
  busy: number;
  load: number;
  load_line: number;
  recent: { command: string; outcome: string; waited: number; ran: number; at: string }[];
}

export interface Budget {
  total: number;
  workers: number;
  coordinator: number;
  reviews: number;
  digest: number;
  merged_prs: number;
  per_merged_pr: number | null;
  seats: { label: string; cost: number; context: number | null }[];
  coordinator_context: number | null;
  restart_tokens: number;
}

export interface Account {
  name: string;
  five_hour: number | null;
  seven_day: number | null;
  resets_at: string | null;
  read_at: string | null;
  verdict: string;
  seats: number;
}

export interface Board {
  version: number;
  now: string;
  seats: Seat[];
  asks: Ask[];
  pulls: Pull[];
  merged_today: Merged[];
  heartbeats: Heartbeat[];
  events_recent: BoardEvent[];
  accounts: Account[];
  pool: { verdict: string; detail: string; cap: number | null } | null;
  budget: Budget | null;
  performance: Performance | null;
  merge_on: boolean;
  last_answer_at: string | null;
  anvild_started_at: string | null;
  badges: { asks: number; workers_failed: boolean; prs_yours: boolean; health_stale: boolean };
}

export interface Terminal {
  label: string;
  text: string;
  attach: string;
}

export interface Problem {
  title: string;
  status: number;
  detail: string;
}

export interface CommandResult {
  ok: true;
  message: string;
  [key: string]: unknown;
}

export class CommandFailed extends Error {
  constructor(readonly problem: Problem) {
    super(problem.detail || problem.title);
  }
}

export async function fetchBoard(): Promise<Board> {
  const answer = await fetch("/api/board", { credentials: "same-origin" });
  if (!answer.ok) throw new CommandFailed(await answer.json());
  return answer.json();
}

export async function fetchTerminal(label: string): Promise<Terminal> {
  const answer = await fetch(`/api/seats/${encodeURIComponent(label)}/terminal`);
  if (!answer.ok) throw new CommandFailed(await answer.json());
  return answer.json();
}

export function newKey(): string {
  return crypto.randomUUID();
}

export async function command(
  name: string,
  args: Record<string, unknown>,
  key: string = newKey(),
): Promise<CommandResult> {
  const answer = await fetch("/api/commands", {
    method: "POST",
    credentials: "same-origin",
    headers: { "Content-Type": "application/json", "Idempotency-Key": key },
    body: JSON.stringify({ name, args }),
  });
  const body = await answer.json();
  if (!answer.ok) throw new CommandFailed(body as Problem);
  return body as CommandResult;
}

export interface StreamHandlers {
  onBoard: (board: Board) => void;
  onState: (state: "live" | "reconnecting") => void;
}

export function stream({ onBoard, onState }: StreamHandlers): () => void {
  let source: EventSource | null = null;
  let retry: ReturnType<typeof setTimeout> | null = null;
  let closed = false;
  let delay = 1000;
  const open = () => {
    source = new EventSource("/api/stream");
    source.onopen = () => {
      delay = 1000;
      onState("live");
    };
    source.onmessage = (event: MessageEvent<string>) => {
      const data = JSON.parse(event.data) as { type: string; board?: Board };
      if (data.type === "patch" && data.board) onBoard(data.board);
    };
    source.onerror = () => {
      source?.close();
      if (closed) return;
      onState("reconnecting");
      retry = setTimeout(open, delay);
      delay = Math.min(delay * 2, 15000);
    };
  };
  open();
  return () => {
    closed = true;
    if (retry) clearTimeout(retry);
    source?.close();
  };
}
