import { test, expect } from "@playwright/test";
import { checkDemo } from "./demo.mjs";

const TREND_URL = "/sleep?view=trend";

test.beforeEach(checkDemo);

async function openTrend(page) {
    await page.goto(TREND_URL);
    await expect(page.locator("#demo-label")).toHaveText("演示数据");
    await expect(page.locator("#page-title")).toHaveText("生理趋势");
}

test("four neutral panels render with disclaimer and no diagnosis or event markers", async ({ page }) => {
    await openTrend(page);
    await expect(page.locator(".trend-card")).toHaveCount(4);
    for (const title of ["心率 (bpm)", "自主神经", "睡眠恢复 (points)", "运动负荷"]) {
        await expect(page.locator(".trend-title", { hasText: title })).toHaveCount(1);
    }
    await expect(page.locator(".trend-end-arrow").first()).toBeVisible();
    await expect(page.locator(".trend-end-delta")).toHaveCount(0);
    await expect(page.locator(".trend-disclaimer")).toContainText("非因果");
    await expect(page.locator(".trend-disclaimer")).toContainText("非诊断");
    const body = await page.locator("body").innerText();
    expect(body).not.toContain("甲亢");
    expect(body).not.toContain("格雷夫斯");
    expect(await page.locator(".trend-card svg").count()).toBe(4);
});

test("hover reveals a safe tooltip with raw and 7-day values", async ({ page }) => {
    await openTrend(page);
    await page.locator(".trend-plot-area").first().hover();
    const tooltip = page.locator(".trend-tooltip").first();
    await expect(tooltip).toBeVisible();
    await expect(tooltip).toContainText("7日");
    expect(await tooltip.locator("img,script,iframe").count()).toBe(0);
    for (const [index, label] of [[2, "觉醒次数"], [3, "跑步均心"], [3, "配速 min/km"]]) {
        const card = page.locator(".trend-card").nth(index);
        await card.locator(".trend-plot-area").hover();
        await expect(card.locator(".trend-tooltip")).toBeVisible();
        await expect(card.locator(".trend-tooltip")).toContainText(label);
    }
});

test("a withheld non-exercise day has no daily value or moving average", async ({ page }) => {
    await page.route("**/api/v1/trend*", async (route) => {
        const response = await route.fetch();
        const payload = await response.json();
        for (const day of payload.days) day.nonexercise_hr = null;
        payload.days.at(-2).nonexercise_hr = 70;
        await route.fulfill({ response, json: payload });
    });
    await openTrend(page);
    const card = page.locator(".trend-card").first();
    await expect(card.locator("circle.trend-series").first()).toBeVisible();
    const plot = card.locator(".trend-plot-area");
    await plot.scrollIntoViewIfNeeded();
    const box = await plot.boundingBox();
    await plot.hover({ position: { x: box.width - 1, y: box.height / 2 } });
    const row = card.locator(".trend-tooltip-row").filter({ hasText: "非运动清醒" });
    await expect(row).toContainText("—（7日 —）");
});

test("uninitialized derived segments degrade only the non-exercise series", async ({ page }) => {
    await page.route("**/api/v1/trend*", async (route) => {
        const response = await route.fetch();
        const payload = await response.json();
        payload.segments_state = "not_initialized";
        for (const day of payload.days) {
            day.nonexercise_hr = null;
            day.nonexercise_n = null;
        }
        await route.fulfill({ response, json: payload });
    });
    await openTrend(page);
    await expect(page.locator(".trend-view .notice")).toContainText("trend-prepare");
    await expect(page.locator(".trend-card")).toHaveCount(4);
});

test("trend view is read-only and readable on narrow screens", async ({ page }) => {
    const methods = [];
    page.on("request", (request) => {
        if (request.url().includes("/api/")) methods.push(request.method());
    });
    for (const width of [320, 390, 1440]) {
        await page.setViewportSize({ width, height: 860 });
        await openTrend(page);
        await expect(page.locator(".trend-card")).toHaveCount(4);
        for (const card of await page.locator(".trend-card").all()) {
            expect((await card.locator("svg").boundingBox()).height).toBeGreaterThan(250);
            const axis = card.locator(".trend-axis").first();
            await expect(axis).toBeVisible();
            const renderedSize = await axis.evaluate((node) =>
                parseFloat(getComputedStyle(node).fontSize) * node.getScreenCTM().a
            );
            expect(renderedSize).toBeGreaterThanOrEqual(14);
            await expect(card.locator(".trend-title")).toHaveCSS("font-size", "20px");
        }
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    }
    expect(methods.length).toBeGreaterThan(0);
    expect(methods.every((method) => method === "GET")).toBe(true);
});
