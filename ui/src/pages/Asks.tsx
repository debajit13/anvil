import { useId, useState } from "react";

import type { Ask, Board } from "../api";
import { Icon, Modal, PageHeader, ShapeLoader, clock, relative, useCommand } from "../components/common";
import { LiveList } from "../components/lists";
import { useBreakpoint } from "../hooks/layout";
import { useReveal } from "../hooks/motion";

function Choices({ ask, picked, onPick }: {
  ask: Ask; picked: number | null; onPick: (option: number) => void;
}) {
  const group = useId();
  return (
    <div role="radiogroup" aria-labelledby={group} className="choices">
      <span id={group} className="sr-only">Choices for: {ask.title}</span>
      {ask.options.map((option, index) => {
        const number = index + 1;
        const checked = picked === number;
        return (
          <button key={option} type="button" role="radio" aria-checked={checked}
            data-recommended={ask.recommended === number && !checked}
            className="choice t-press text-body-l"
            onClick={() => onPick(number)}
            onKeyDown={(event) => {
              const step = event.key === "ArrowDown" ? 1 : event.key === "ArrowUp" ? -1 : 0;
              if (!step) return;
              event.preventDefault();
              const next = ((index + step + ask.options.length) % ask.options.length) + 1;
              onPick(next);
              const sibling = event.currentTarget.parentElement
                ?.querySelectorAll<HTMLButtonElement>('[role="radio"]')[next - 1];
              sibling?.focus();
            }}>
            <Icon name={checked ? "radio_button_checked" : "radio_button_unchecked"} filled={checked} />
            <span className="flex-1">{option}</span>
            {ask.recommended === number && (
              <span className="text-label-m font-bold uppercase tracking-[0.1em]">recommended</span>
            )}
          </button>
        );
      })}
    </div>
  );
}

function AnswerForm({ ask, onSent }: { ask: Ask; onSent: () => void }) {
  const [picked, setPicked] = useState<number | null>(ask.recommended);
  const [words, setWords] = useState("");
  const { run, busy } = useCommand();
  const ready = picked !== null || words.trim().length > 0;
  const send = async () => {
    const done = await run("ask.answer", { id: ask.id, option: picked, words });
    if (done) onSent();
  };
  return (
    <div className="flex flex-col gap-4">
      {ask.options.length > 0 && <Choices ask={ask} picked={picked} onPick={setPicked} />}
      <label className="flex flex-col gap-1 text-label-l text-on-srf-v">
        <span>{ask.options.length ? "Add a note (optional)" : "Your answer"}</span>
        <textarea className="field text-body-l" rows={2} value={words}
          placeholder="Say more, or answer in your own words"
          onChange={(event) => setWords(event.target.value)} />
      </label>
      <div className="flex justify-end">
        <button type="button" className="btn btn-m btn-filled t-press" disabled={!ready || busy !== null}
          onClick={() => void send()}>
          {busy ? <ShapeLoader small label="Sending" /> : <Icon name="send" />}
          Send answer
        </button>
      </div>
    </div>
  );
}

function AskCard({ ask, open, onToggle, index, burst, now }: {
  ask: Ask; open: boolean; onToggle: () => void; index: number; burst: number; now: string;
}) {
  const size = useBreakpoint();
  const [sheet, setSheet] = useState(false);
  const revealed = useReveal<HTMLElement>(index, burst);
  const body = useId();
  const who = ask.seat_label ?? (ask.seat ? "a worker" : "the coordinator");
  return (
    <article ref={revealed} data-rv className="ask" data-open={open}>
      <h3>
        <button type="button" aria-expanded={open} aria-controls={body} onClick={onToggle}
          className="flex w-full items-start gap-4 p-5 text-left sm:p-6">
          <span className="min-w-0 flex-1">
            <span className="mb-1 flex flex-wrap items-center gap-2 text-label-m">
              <span>{who}</span>
              {ask.ticket && <span>· {ask.ticket}</span>}
              <span>· {relative(ask.created_at, now)}</span>
              {ask.urgency >= 3 && <span className="chip chip-needs_you h-6">urgent</span>}
            </span>
            <span className={`block font-brand text-title-l ${open ? "font-bold" : ""}`}>{ask.title}</span>
          </span>
          <Icon name="add" className="ask-toggle mt-1 text-[28px]" />
        </button>
      </h3>
      <div id={body} className="expand" data-open={open}>
        <div>
          <div className="flex flex-col gap-4 px-5 pb-6 sm:px-6">
            <p className="text-body-l"><span className="font-bold">Why you: </span>{ask.why}</p>
            {ask.details && (
              <pre className="whitespace-pre-wrap rounded-sm bg-srf-1 p-3 font-plain text-body-m text-on-srf">{ask.details}</pre>
            )}
            {ask.links.length > 0 && (
              <ul className="flex flex-wrap gap-3 text-body-m">
                {ask.links.map((link) => (
                  <li key={link}><a className="link" href={link} target="_blank" rel="noreferrer">{link}</a></li>
                ))}
              </ul>
            )}
            {open && size !== "compact" && <AnswerForm ask={ask} onSent={onToggle} />}
            {open && size === "compact" && (
              <button type="button" className="btn btn-m btn-filled t-press self-stretch"
                onClick={() => setSheet(true)}>
                <Icon name="reply" /> Answer
              </button>
            )}
          </div>
        </div>
      </div>
      {size === "compact" && (
        <Modal open={sheet} onClose={() => setSheet(false)} title={ask.title} actions={null}>
          <AnswerForm ask={ask} onSent={() => {
            setSheet(false);
            onToggle();
          }} />
        </Modal>
      )}
    </article>
  );
}

function AllClear({ last }: { last: string | null }) {
  return (
    <section data-hero="all-clear" aria-label="All clear"
      className="relative flex flex-col items-center gap-6 py-16 text-center">
      <div aria-hidden="true" className="all-clear-shape" />
      <div className="absolute inset-0 flex flex-col items-center justify-center gap-2">
        <p className="font-brand text-display-l font-bold text-on-pri-c">All clear</p>
        <p className="text-body-l text-on-pri-c">
          {last ? `Last answer at ${clock(last)}` : "Nothing needs you yet"}
        </p>
      </div>
    </section>
  );
}

function NotifyButton() {
  const supported = "Notification" in window;
  const [state, setState] = useState(supported ? Notification.permission : "denied");
  if (!supported || state !== "default") return null;
  return (
    <button type="button" className="btn btn-tonal t-press"
      onClick={() => void Notification.requestPermission().then(setState)}>
      <Icon name="notifications" /> Notify me of new asks
    </button>
  );
}

export function AsksPage({ board, burst }: { board: Board; burst: number }) {
  const [openId, setOpenId] = useState<number | null>(board.asks[0]?.id ?? null);
  const count = board.asks.length;
  return (
    <div>
      <PageHeader eyebrow="For you" title="Asks"><NotifyButton /></PageHeader>
      {count === 0 ? <AllClear last={board.last_answer_at} /> : (
        <>
          <p className="mb-6 font-brand text-display-l font-bold text-on-srf">
            {count} {count === 1 ? "question waits" : "questions wait"}
            <span className="block text-body-l font-normal text-on-srf-v">
              for your word. Open one, pick an answer, send it to the worker that asked.
            </span>
          </p>
          <LiveList className="flex flex-col gap-3" items={board.asks} keyOf={(ask) => `${ask.id}`}
            render={(ask, index) => (
              <AskCard ask={ask} index={index} burst={burst} now={board.now}
                open={openId === ask.id}
                onToggle={() => setOpenId((id) => (id === ask.id ? null : ask.id))} />
            )} />
        </>
      )}
    </div>
  );
}
