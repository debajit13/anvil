import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const TOKEN = "fixture-token-for-page-tests";
const WIDTHS = [390, 768, 1024, 1440];
const THEMES = ["light", "dark"] as const;
const PAGES = ["/", "/workers", "/prs", "/limits", "/health"];

async function signIn(page: Page, theme: "light" | "dark", width: number) {
  await page.setViewportSize({ width, height: 900 });
  await page.context().addCookies([{
    name: "anvil_board", value: TOKEN, domain: "127.0.0.1", path: "/", httpOnly: true,
  }]);
  await page.addInitScript((chosen) => localStorage.setItem("theme", chosen), theme);
}

async function settled(page: Page) {
  await page.waitForFunction(() =>
    [...document.querySelectorAll("[data-rv]")].every((n) => n.getAttribute("data-rv") === "in"));
  await page.waitForTimeout(900);
}

for (const theme of THEMES) {
  for (const width of WIDTHS) {
    test(`every page in ${theme} at ${width}px passes the contrast scan`, async ({ page }) => {
      await signIn(page, theme, width);
      for (const path of PAGES) {
        await page.goto(path);
        await expect(page.locator("main h1")).toBeVisible();
        await settled(page);
        expect(await page.evaluate(() => document.documentElement.classList.contains("dark")))
          .toBe(theme === "dark");
        const scan = await new AxeBuilder({ page }).withTags(["wcag2a", "wcag2aa"]).analyze();
        const found = scan.violations.map((v) =>
          `${path} ${v.id}: ${v.nodes.slice(0, 3).map((n) => n.target.join(" ")).join(" | ")}`);
        expect(found).toEqual([]);
        await page.screenshot({ path: `test-results/shots/${theme}-${width}${path.replace(/\//g, "_") || "_"}.png` });
      }
    });
  }
}

test("the navigation is a bar on compact and a rail above it", async ({ page }) => {
  await signIn(page, "light", 390);
  await page.goto("/");
  const nav = page.getByRole("navigation", { name: "Destinations" });
  expect((await nav.boundingBox())?.y).toBeGreaterThan(700);
  await page.setViewportSize({ width: 1024, height: 900 });
  await expect.poll(async () => (await nav.boundingBox())?.width).toBe(96);
  expect((await nav.boundingBox())?.x).toBe(0);
  await page.setViewportSize({ width: 1440, height: 900 });
  await expect.poll(async () => (await nav.boundingBox())?.width).toBe(240);
});

test("the asks badge counts open asks", async ({ page }) => {
  await signIn(page, "light", 1440);
  await page.goto("/");
  await expect(page.getByRole("link", { name: /Asks, \d+ open/ })).toBeVisible();
});

test("a worker's detail shows its terminal", async ({ page }) => {
  await signIn(page, "light", 1440);
  await page.goto("/workers/sbx-13");
  await expect(page.getByRole("region", { name: "sbx-13 terminal" })).toContainText("step 59");
});

test("under reduced motion no animation runs", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await signIn(page, "light", 1440);
  for (const path of ["/", "/workers", "/prs"]) {
    await page.goto(path);
    await settled(page);
    const running = await page.evaluate(() =>
      document.getAnimations().filter((a) => a.playState === "running").length);
    expect(running).toBe(0);
  }
});

test("Escape closes the stop-all dialog and returns focus", async ({ page }) => {
  await signIn(page, "light", 1440);
  await page.goto("/");
  const stop = page.getByRole("button", { name: "Stop all" });
  await stop.click();
  await expect(page.getByRole("dialog", { name: "Stop every worker?" })).toBeVisible();
  await expect(page.getByRole("button", { name: /Stop \d+ workers/ })).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(stop).toBeFocused();
});

test("answering an ask sends it and the board drops it", async ({ page }) => {
  await signIn(page, "light", 1440);
  await page.goto("/");
  const first = page.locator("article.ask").first();
  await expect(first).toBeVisible();
  const before = await page.locator("article.ask").count();
  await first.getByRole("radio").first().click();
  await first.getByRole("button", { name: "Send answer" }).click();
  await expect(page.getByRole("status").filter({ hasText: /Answer sent to sbx-/ })).toBeVisible();
  await expect(page.locator("article.ask:not([aria-hidden])")).toHaveCount(before - 1, { timeout: 5000 });
});

test("the board is an installable app with a page for when anvild is down", async ({ page }) => {
  await signIn(page, "light", 1440);
  await page.goto("/");
  const cdp = await page.context().newCDPSession(page);
  const { installabilityErrors } = await cdp.send("Page.getInstallabilityErrors");
  expect(installabilityErrors.filter((e) => e.errorId !== "in-incognito")).toEqual([]);
  await page.evaluate(() => navigator.serviceWorker.ready);
  await page.reload();
  await page.context().setOffline(true);
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Anvil is not running" })).toBeVisible();
});
