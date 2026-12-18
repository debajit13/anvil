import type { Account, Board, Budget, Performance } from "../api";
import { Icon, PageHeader, clock, relative, until } from "../components/common";

const HIGH = 0.8;

function Bar({ label, share }: { label: string; share: number | null }) {
  const value = share ?? 0;
  const percent = Math.round(value * 100);
  return (
    <div className="flex flex-col gap-1">
      <div className="flex justify-between text-label-l text-on-srf-v">
        <span>{label}</span><span>{share === null ? "unknown" : `${percent}%`}</span>
      </div>
      <div className="progress" role="progressbar" aria-label={`${label} used`}
        aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}
        data-level={value >= HIGH ? "high" : "ok"}>
        <span style={{ width: `${percent}%` }} />
      </div>
    </div>
  );
}

function AccountCard({ account, now }: { account: Account; now: string }) {
  return (
    <article className="card flex flex-col gap-4 p-5">
      <div className="flex items-center justify-between gap-3">
        <h3 className="font-brand text-title-l text-on-srf">{account.name}</h3>
        <span className={`chip ${account.verdict === "ok" ? "chip-working" : "chip-needs_you"}`}>
          {account.verdict}
        </span>
      </div>
      <Bar label="5 hours" share={account.five_hour} />
      <Bar label="7 days" share={account.seven_day} />
      <p className="text-body-m text-on-srf-v">
        {account.seats} {account.seats === 1 ? "worker" : "workers"}
        {account.resets_at ? ` · week resets ${until(account.resets_at, now)}` : ""}
        {account.read_at ? ` · read ${relative(account.read_at, now)}` : ""}
      </p>
    </article>
  );
}

function money(value: number | null): string {
  return value === null ? "—" : `$${value.toFixed(2)}`;
}

function thousands(value: number | null): string {
  return value === null ? "—" : `${Math.round(value / 1000)}K`;
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col gap-1 rounded-lg bg-srf-1 p-4">
      <span className="text-label-l text-on-srf-v">{label}</span>
      <span className="font-brand text-title-l text-on-srf">{value}</span>
    </div>
  );
}

function BudgetSection({ budget }: { budget: Budget }) {
  const context = budget.coordinator_context;
  return (
    <section aria-label="Budget" className="mt-8 flex flex-col gap-4">
      <h2 className="font-brand text-title-l text-on-srf">Budget today</h2>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Spent" value={money(budget.total)} />
        <Stat label="Workers" value={money(budget.workers)} />
        <Stat label="Coordinator" value={money(budget.coordinator)} />
        <Stat label={`Per merged PR (${budget.merged_prs})`} value={money(budget.per_merged_pr)} />
      </div>
      {context !== null && (
        <div className="card p-5">
          <Bar label={`Coordinator context · ${thousands(context)} of ${thousands(budget.restart_tokens)} before a fresh start`}
            share={Math.min(1, context / budget.restart_tokens)} />
        </div>
      )}
      {budget.seats.length > 0 && (
        <ul className="card flex flex-col divide-y divide-out-v px-5">
          {budget.seats.map((seat) => (
            <li key={seat.label} className="flex items-center justify-between gap-4 py-3 text-body-m">
              <span className="font-bold text-on-srf">{seat.label}</span>
              <span className="text-on-srf-v">context {thousands(seat.context)} · {money(seat.cost)}</span>
            </li>
          ))}
        </ul>
      )}
      <p className="text-body-m text-on-srf-v">
        API-equivalent cost from Claude Code&apos;s own statusline, since midnight UTC. Reviews {money(budget.reviews)}, digest {money(budget.digest)}.
      </p>
    </section>
  );
}

export function LimitsPage({ board }: { board: Board }) {
  return (
    <div>
      <PageHeader eyebrow="Usage" title="Limits" />
      {board.pool && (
        <p className="mb-6 rounded-lg bg-srf-1 p-4 text-body-l text-on-srf">
          <span className="font-bold">Pool: {board.pool.verdict}. </span>{board.pool.detail}
        </p>
      )}
      {board.accounts.length ? (
        <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
          {board.accounts.map((a) => <AccountCard key={a.name} account={a} now={board.now} />)}
        </div>
      ) : (
        <p className="text-body-l text-on-srf-v">
          No account readings yet. List profiles in config [accounts] profiles; anvild reads
          their 5-hour and 7-day usage every few minutes.
        </p>
      )}
      {board.budget && <BudgetSection budget={board.budget} />}
    </div>
  );
}

function PerformanceSection({ performance }: { performance: Performance }) {
  return (
    <section aria-label="Performance" className="flex flex-col gap-3">
      <h2 className="font-brand text-title-l text-on-srf">Performance</h2>
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Heavy slots busy" value={`${performance.busy} of ${performance.slots}`} />
        <Stat label="Load average" value={performance.load.toFixed(2)} />
        <Stat label="Held back above" value={performance.load_line.toFixed(1)} />
        <Stat label="Cores" value={String(performance.cores)} />
      </div>
      {performance.recent.length > 0 && (
        <ul className="card flex flex-col divide-y divide-out-v px-5">
          {performance.recent.map((run) => (
            <li key={`${run.at}-${run.command}`} className="flex items-center gap-4 py-3 text-body-m">
              <span className="w-16 flex-none whitespace-nowrap font-mono text-body-s text-on-srf-v">{clock(run.at)}</span>
              <span className="min-w-0 flex-1 truncate font-mono text-on-srf">{run.command}</span>
              <span className="flex-none text-on-srf-v">{run.outcome} · waited {run.waited}s · ran {run.ran}s</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function HealthPage({ board }: { board: Board }) {
  return (
    <div className="flex flex-col gap-8">
      <PageHeader eyebrow={board.anvild_started_at
        ? `anvild up since ${clock(board.anvild_started_at)}` : "anvild"} title="Health" />
      <section aria-label="Loops">
        <h2 className="mb-3 font-brand text-title-l text-on-srf">Loops</h2>
        <ul className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
          {board.heartbeats.map((beat) => {
            const bad = beat.stale || !beat.ok;
            return (
              <li key={beat.loop} className="card flex items-center gap-3 p-4">
                <Icon name={bad ? "heart_broken" : "favorite"} filled
                  className={bad ? "text-err" : "text-pri"} />
                <div className="min-w-0 flex-1">
                  <p className="font-brand text-title-m text-on-srf">{beat.loop}</p>
                  <p className="truncate text-body-m text-on-srf-v">
                    {beat.stale ? "stale: " : ""}{relative(beat.at, board.now)} · {beat.ticks} ticks
                    {beat.error ? ` · ${beat.error}` : ""}
                  </p>
                </div>
              </li>
            );
          })}
        </ul>
      </section>
      {board.performance && <PerformanceSection performance={board.performance} />}
      <section aria-label="Recent events">
        <h2 className="mb-3 font-brand text-title-l text-on-srf">Recent events</h2>
        <ol className="flex flex-col gap-1">
          {board.events_recent.map((event) => (
            <li key={event.id} className="flex gap-3 rounded-sm px-3 py-2 text-body-m hover:bg-srf-1">
              <span className="w-16 flex-none whitespace-nowrap font-mono text-body-s text-on-srf-v">{clock(event.ts)}</span>
              <span className={`w-28 flex-none truncate font-bold ${event.verdict === "wake" ? "text-ter" : "text-on-srf-v"}`}>
                {event.kind}
              </span>
              <span className="min-w-0 flex-1 text-on-srf">{event.text}</span>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}
