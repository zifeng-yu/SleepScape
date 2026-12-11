import { expect, test } from "@playwright/test";
import { checkDemo } from "./demo.mjs";

test.beforeEach(checkDemo);
const url = "/sleep?view=personal-trend&end=2026-11-09&days=30";

test("personal comparison uses the real synthetic projection and shares date selection across plots", async ({ page }) => {
    const methods = [];
    page.on("request", (r) => { if (r.url().includes("/api/")) methods.push(r.method()); });
    await page.setViewportSize({width: 320, height: 840});
    await page.goto(url);
    await expect(page.locator("#demo-label")).toHaveText("演示数据");
    await expect(page.getByRole("heading", {name:"个人趋势对照"})).toBeVisible();
    await expect(page.locator(".personal-plot svg")).toHaveCount(5);
    const cardiac = page.locator(".personal-card").first();
    await expect(cardiac.locator(".personal-band").first()).toBeVisible();
    await expect(cardiac.locator(".personal-marker")).toBeVisible();
    for (const width of [1200, 320]) {
        await page.setViewportSize({width,height:840});
        const svg = cardiac.locator("svg");
        expect((await svg.boundingBox()).height).toBeGreaterThanOrEqual(180);
        await expect.poll(() => svg.locator(".trend-axis").first().evaluate((node) =>
            parseFloat(getComputedStyle(node).fontSize) * node.getScreenCTM().a
        )).toBeGreaterThanOrEqual(13);
    }
    await expect(cardiac.locator(".personal-readout")).toContainText("2026-11-09");
    await cardiac.locator("svg").focus();
    await page.keyboard.press("ArrowLeft");
    await expect(page.getByLabel("查看日值")).toHaveValue("2026-11-08");
    await expect(cardiac.locator(".personal-readout")).toContainText("2026-11-08");
    const raw = await cardiac.locator(".personal-point,.personal-outside").count();
    await page.getByLabel("比较方式").selectOption("summer");
    await expect(cardiac.locator(".personal-band")).toHaveCount(0);
    expect(await cardiac.locator(".personal-point,.personal-outside").count()).toBe(raw);
    await expect(cardiac.locator(".personal-readout")).toContainText("历史同组");
    await cardiac.getByText("逐日数据与窗口对照").click();
    await expect(cardiac.getByRole("table", {name:"睡眠平均心率逐日数据"})).toBeVisible();
    expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.getByLabel("范围", {exact:true}).selectOption("90");
    await expect(page).toHaveURL(/days=90/);
    await expect(page.locator(".personal-summary")).toContainText("90 个自然日");
    await page.goBack();
    await expect(page.locator(".personal-summary")).toContainText("30 个自然日");
    await page.getByLabel("截止日期").fill("2026-11-08");
    await expect(page).toHaveURL(/end=2026-11-08/);
    expect(methods.length).toBeGreaterThan(0);
    expect(methods.every((method) => method === "GET")).toBe(true);
});

test("old views make no personal requests and a missing package keeps daily values visible", async ({ page }) => {
    const personalCalls = [];
    await page.route("**/api/v1/personal-trend?*", async (route) => {
        personalCalls.push(route.request().url());
        const response = await route.fetch();
        const data = await response.json();
        data.baseline_state = "not_imported";
        await route.fulfill({response, json:data});
    });
    await page.goto("/sleep?view=trend");
    await expect(page.locator(".trend-card")).toHaveCount(4);
    expect(personalCalls).toHaveLength(0);
    await page.goto(url);
    await expect(page.locator(".personal-view .notice")).toContainText("尚无启用");
    await expect(page.locator(".personal-point,.personal-outside").first()).toBeVisible();
});
