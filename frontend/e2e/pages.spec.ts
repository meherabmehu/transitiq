import { expect, test, type Page } from "@playwright/test";

const PAGES: [string, string][] = [
  ["/", "Command Center"],
  ["/forecast", "Traffic Forecast"],
  ["/incidents", "Incidents"],
  ["/routes", "Route Planner"],
  ["/emergency", "Emergency Response"],
  ["/impact", "Network Impact Lab"],
  ["/twin", "Digital Twin"],
  ["/research", "Analytics & Research"],
];

function watchErrors(page: Page) {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  page.on("console", (m) => {
    // Map tiles from openstreetmap.org are optional; offline runs log failed tile fetches.
    if (m.type() === "error" && !/tile\.openstreetmap|ERR_INTERNET_DISCONNECTED|Failed to load resource/.test(m.text())) errors.push(m.text());
  });
  return errors;
}

for (const [path, title] of PAGES) {
  test(`${title} loads with real data and no script errors`, async ({ page }) => {
    const errors = watchErrors(page);
    await page.goto(path);
    await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
    // provenance is always labelled
    await expect(page.getByRole("main").getByText(/^(Synthetic data|Simulation|Real map data \(OSM\)|Recorded experiment|Forecast)$/).first()).toBeVisible();
    // no page-level error state once data has loaded
    await page.waitForLoadState("networkidle").catch(() => undefined);
    await expect(page.getByText("Server unreachable")).toHaveCount(0);
    expect(errors).toEqual([]);
  });
}

test("public visitors see operator actions as sign-in prompts, not broken buttons", async ({ page }) => {
  await page.goto("/impact");
  await page.getByRole("radio", { name: "Run a what-if" }).click();
  await expect(page.getByRole("main").getByText(/sign in|operator/i).first()).toBeVisible();
});

test("keyboard users can skip to the main content", async ({ page, isMobile }) => {
  test.skip(isMobile, "keyboard navigation is checked on desktop");
  await page.goto("/research");
  await page.keyboard.press("Tab");
  const skip = page.getByRole("link", { name: /skip to/i });
  await expect(skip).toBeFocused();
});

test("help explains each page in plain language", async ({ page }) => {
  await page.goto("/twin");
  await page.getByRole("button", { name: /how to read this page/i }).click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByRole("dialog")).toContainText("same");
});
