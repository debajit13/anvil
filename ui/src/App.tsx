import { useEffect } from "react";

import { Icon, ShapeLoader, SnackbarHost } from "./components/common";
import { DESTINATIONS, Navigation, TopBar, railWidth } from "./components/shell";
import { useLiveBoard } from "./hooks/board";
import { useBreakpoint } from "./hooks/layout";
import { useRoute, type Place } from "./hooks/route";
import { AsksPage } from "./pages/Asks";
import { PrsPage } from "./pages/Prs";
import { HealthPage, LimitsPage } from "./pages/Status";
import { WorkersPage } from "./pages/Workers";

function titleFor(place: Place): { eyebrow: string; title: string } {
  const label = DESTINATIONS.find((d) => d.page === place.page)?.label ?? "Anvil";
  if (place.page === "workers" && place.label) return { eyebrow: "Worker", title: place.label };
  return { eyebrow: "Anvil", title: place.page === "asks" ? "For you" : label };
}

function SignedOut() {
  return (
    <main className="mx-auto flex max-w-lg flex-col items-start gap-4 p-8">
      <Icon name="lock" className="text-[48px] text-pri" />
      <h1 className="font-brand text-headline-l text-on-srf">Sign in to the board</h1>
      <p className="text-body-l text-on-srf-v">
        In a terminal run <code className="font-mono">anvil web open</code>. It opens a one-time
        link that signs this browser in.
      </p>
    </main>
  );
}

export function App() {
  const place = useRoute();
  const size = useBreakpoint();
  const live = useLiveBoard();
  const { board } = live;
  const heading = titleFor(place);

  useEffect(() => {
    const mark = () => document.documentElement.setAttribute("data-hidden", String(document.hidden));
    mark();
    document.addEventListener("visibilitychange", mark);
    return () => document.removeEventListener("visibilitychange", mark);
  }, []);

  useEffect(() => {
    document.title = board?.badges.asks ? `(${board.badges.asks}) Anvil` : "Anvil";
  }, [board?.badges.asks]);

  if (live.link === "signed-out") return <SignedOut />;

  let page = null;
  if (board) {
    switch (place.page) {
      case "asks":
        page = <AsksPage board={board} burst={live.burst} />;
        break;
      case "workers":
        page = <WorkersPage board={board} burst={live.burst} label={place.label} fresh={live.freshMerges} />;
        break;
      case "prs":
        page = <PrsPage board={board} tab={place.tab} />;
        break;
      case "limits":
        page = <LimitsPage board={board} />;
        break;
      case "health":
        page = <HealthPage board={board} />;
        break;
    }
  }

  return (
    <SnackbarHost>
      <Navigation current={place.page} board={board} />
      <div style={{ paddingLeft: railWidth(size) }}
        className={size === "compact" ? "pb-24" : "pb-10"}>
        <TopBar eyebrow={heading.eyebrow} title={heading.title} board={board} />
        <main className={`mx-auto max-w-[1600px] pt-6 ${size === "compact" ? "px-4" : "px-6"}`}>
          {live.link === "reconnecting" && (
            <p role="status" className="mb-4 flex items-center gap-2 text-body-m text-on-srf-v">
              <ShapeLoader small label="Reconnecting" /> Reconnecting to anvild…
            </p>
          )}
          {page ?? (
            <div className="grid place-items-center py-24"><ShapeLoader label="Loading the board" /></div>
          )}
        </main>
      </div>
      <div className="sr-only" aria-live="polite">{live.announcement}</div>
    </SnackbarHost>
  );
}
