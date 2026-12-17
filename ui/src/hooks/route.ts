import { useEffect, useState, type MouseEvent } from "react";

export type Place =
  | { page: "asks" }
  | { page: "workers"; label?: string }
  | { page: "prs"; tab: "open" | "merged" }
  | { page: "limits" }
  | { page: "health" };

export type Page = Place["page"];

export function parse(path: string): Place {
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  switch (parts[0]) {
    case "workers":
      return parts[1] ? { page: "workers", label: parts[1] } : { page: "workers" };
    case "prs":
      return { page: "prs", tab: parts[1] === "merged" ? "merged" : "open" };
    case "limits":
      return { page: "limits" };
    case "health":
      return { page: "health" };
    default:
      return { page: "asks" };
  }
}

export function href(place: Place): string {
  switch (place.page) {
    case "asks":
      return "/";
    case "workers":
      return place.label ? `/workers/${encodeURIComponent(place.label)}` : "/workers";
    case "prs":
      return place.tab === "merged" ? "/prs/merged" : "/prs";
    default:
      return `/${place.page}`;
  }
}

const listeners = new Set<() => void>();
const navigation = window.history;

export function go(to: string): void {
  if (to === location.pathname) return;
  navigation.pushState(null, "", to);
  listeners.forEach((listener) => listener());
  window.scrollTo({ top: 0 });
}

export function follow(event: MouseEvent<HTMLAnchorElement>): void {
  if (event.defaultPrevented || event.button !== 0) return;
  if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  event.preventDefault();
  go(event.currentTarget.getAttribute("href") ?? "/");
}

export function useRoute(): Place {
  const [place, setPlace] = useState(() => parse(location.pathname));
  useEffect(() => {
    const change = () => setPlace(parse(location.pathname));
    listeners.add(change);
    window.addEventListener("popstate", change);
    return () => {
      listeners.delete(change);
      window.removeEventListener("popstate", change);
    };
  }, []);
  return place;
}
