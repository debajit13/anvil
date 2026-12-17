import { describe, expect, it } from "vitest";

import { QUIET_PATCH, revealDelay } from "../hooks/motion";
import { href, parse } from "../hooks/route";

describe("routes", () => {
  it.each([
    ["/", { page: "asks" }],
    ["/workers", { page: "workers" }],
    ["/workers/sbx-3", { page: "workers", label: "sbx-3" }],
    ["/prs", { page: "prs", tab: "open" }],
    ["/prs/merged", { page: "prs", tab: "merged" }],
    ["/health", { page: "health" }],
    ["/nowhere", { page: "asks" }],
  ])("%s parses and round-trips", (path, place) => {
    expect(parse(path)).toEqual(place);
    if (path !== "/nowhere") expect(href(parse(path))).toBe(path);
  });
});

describe("reveal stagger", () => {
  it("staggers the first six by 70 ms", () => {
    expect([0, 1, 5].map((i) => revealDelay(i, 3))).toEqual(["0ms", "70ms", "350ms"]);
  });
  it("does not stagger past six", () => {
    expect(revealDelay(6, 3)).toBe("0ms");
  });
  it("does not stagger a large patch", () => {
    expect(revealDelay(2, QUIET_PATCH + 1)).toBe("0ms");
  });
});
