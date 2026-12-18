import type { Board, Merged, Pull, Turn } from "../api";
import { Icon, PageHeader, clock, useCommand } from "../components/common";
import { LiveList } from "../components/lists";
import { follow, href } from "../hooks/route";

const TURN: Record<Turn, { words: string; chip: string; icon: string }> = {
  you: { words: "your turn", chip: "chip-needs_you", icon: "front_hand" },
  worker: { words: "worker's turn", chip: "chip-working", icon: "construction" },
  ci: { words: "CI running", chip: "chip-idle", icon: "hourglass_top" },
  anvil: { words: "Anvil's turn", chip: "chip-idle", icon: "smart_toy" },
  done: { words: "done", chip: "chip-merged", icon: "check" },
};

function Checks({ pull }: { pull: Pull }) {
  const { passed, failed, pending } = pull.checks;
  return (
    <span className="inline-flex items-center gap-3 text-body-m text-on-srf-v">
      <span className="inline-flex items-center gap-1"><Icon name="check_circle" className="text-[18px]" />{passed}</span>
      {failed > 0 && (
        <span className="inline-flex items-center gap-1 font-bold text-err"><Icon name="cancel" className="text-[18px]" />{failed} failing</span>
      )}
      {pending > 0 && (
        <span className="inline-flex items-center gap-1"><Icon name="pending" className="text-[18px]" />{pending} pending</span>
      )}
    </span>
  );
}

function reviewWords(pull: Pull): string {
  const review = pull.review;
  if (!review) return "Claude review not queued";
  if (review.error) return `Claude review: ${review.error}`;
  return `Claude review round ${review.round}: ${review.verdict}`;
}

function PullCard({ pull }: { pull: Pull }) {
  const { run, busy } = useCommand();
  const turn = TURN[pull.turn];
  return (
    <article className="card flex flex-col gap-3 p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <p className="text-label-m text-on-srf-v">{pull.repo} #{pull.number} · {pull.head}</p>
          <h3 className="font-brand text-title-l text-on-srf">
            <a className="hover:underline" href={pull.url} target="_blank" rel="noreferrer">{pull.title}</a>
          </h3>
        </div>
        <span className={`chip ${turn.chip}`}><Icon name={turn.icon} className="text-[18px]" />{turn.words}</span>
      </div>
      <div className="flex flex-wrap items-center gap-x-6 gap-y-2">
        <Checks pull={pull} />
        <span className="text-body-m text-on-srf-v">{reviewWords(pull)}</span>
        {pull.threads > 0 && <span className="text-body-m text-on-srf-v">{pull.threads} open threads</span>}
      </div>
      {pull.unmet.length > 0 && (
        <ul className="flex flex-col gap-1 rounded-sm bg-srf-1 p-3 text-body-m text-on-srf">
          {pull.unmet.map((reason) => (
            <li key={reason} className="flex gap-2"><Icon name="radio_button_unchecked" className="text-[18px] text-on-srf-v" />{reason}</li>
          ))}
        </ul>
      )}
      <div className="flex justify-end">
        {pull.held ? (
          <button type="button" className="btn btn-tonal t-press" disabled={busy !== null}
            onClick={() => void run("pr.unhold", { url: pull.url })}>
            <Icon name="lock_open" /> Release hold
          </button>
        ) : (
          <button type="button" className="btn btn-text t-press" disabled={busy !== null}
            onClick={() => void run("pr.hold", { url: pull.url, reason: "held from the board" })}>
            <Icon name="lock" /> Hold
          </button>
        )}
      </div>
    </article>
  );
}

function MergedRow({ merged }: { merged: Merged }) {
  return (
    <li className="card flex items-center gap-4 p-4">
      <span className="grid h-10 w-10 flex-none place-items-center bg-pri-c text-on-pri-c"
        style={{ clipPath: "var(--s-circle)" }} aria-hidden="true"><Icon name="merge" /></span>
      <div className="min-w-0 flex-1">
        <a className="font-brand text-title-m text-on-srf hover:underline" href={merged.url}
          target="_blank" rel="noreferrer">{merged.title || merged.url}</a>
        <p className="text-body-m text-on-srf-v">
          {merged.repo} #{merged.number} · {merged.head} · {clock(merged.at)} by {merged.by}
        </p>
      </div>
    </li>
  );
}

export function PrsPage({ board, tab }: { board: Board; tab: "open" | "merged" }) {
  const tabs = [
    { id: "open" as const, words: `Open (${board.pulls.length})` },
    { id: "merged" as const, words: `Merged today (${board.merged_today.length})` },
  ];
  return (
    <div>
      <PageHeader eyebrow="Pull requests" title="PRs" />
      <div role="tablist" aria-label="Pull requests" className="tabs mb-6 flex border-b border-out-v">
        {tabs.map((t) => (
          <a key={t.id} role="tab" aria-selected={tab === t.id}
            href={href({ page: "prs", tab: t.id })} onClick={follow}
            className="t-press inline-flex items-center text-title-s">{t.words}</a>
        ))}
      </div>
      {tab === "open" ? (
        board.pulls.length ? (
          <LiveList className="flex flex-col" items={board.pulls} keyOf={(p) => p.url}
            render={(pull) => <div className="pb-3"><PullCard pull={pull} /></div>} />
        ) : <p className="text-body-l text-on-srf-v">No open pull requests are tracked.</p>
      ) : board.merged_today.length ? (
        <ul className="flex flex-col gap-3">{board.merged_today.map((m) => <MergedRow key={m.url} merged={m} />)}</ul>
      ) : <p className="text-body-l text-on-srf-v">Nothing merged in the last 24 hours.</p>}
    </div>
  );
}
