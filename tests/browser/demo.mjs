import { expect } from "@playwright/test";

// All dashboard tests verify the synthetic backend before opening a page.
export async function checkDemo({ request, page }) {
    const response = await request.get("/api/v1/status");
    expect(response.ok()).toBe(true);
    expect((await response.json()).demo).toBe(true);
    page.on("pageerror", (error) => { throw error; });
}

export const NIGHT = "2026-11-09";
export const NIGHT_URL = `/sleep?view=night&date=${NIGHT}`;

export async function openNight(page, url = NIGHT_URL) {
    await page.goto(url);
    await expect(page.locator("#demo-label")).toHaveText("演示数据");
    await expect(page.getByRole("heading", { name: "夜晚详情", exact: true })).toBeVisible();
    await expect(page.locator("#chart-shell")).toHaveAttribute("aria-busy", "false");
    await expect(page.locator(".chart-canvas")).toBeVisible();
}

export const timelineResponse = (response) =>
    response.url().includes(`/nights/${NIGHT}/timeline?`) &&
    response.status() === 200;

export function visibleCanvasY(page, box, offset = 80) {
    // The expanded tracks may be taller than the viewport after scrolling.
    // Place gestures in the visible canvas instead of an offscreen row header.
    const top = Math.max(12, box.y + 1);
    const bottom = Math.min(page.viewportSize().height - 12, box.y + box.height - 1);
    return Math.max(top, Math.min(bottom, box.y + offset));
}

export async function plotPoint(page, payload, timestamp, relativeY = 80) {
    const canvas = page.locator(".chart-canvas");
    await canvas.scrollIntoViewIfNeeded();
    const box = await canvas.boundingBox();
    const left = box.width < 500 ? 55 : 76;
    const fraction =
        (Date.parse(timestamp) - Date.parse(payload.window.start)) /
        (Date.parse(payload.window.end) - Date.parse(payload.window.start));
    return {
        x: box.x + left + fraction * (box.width - left - 14),
        y: visibleCanvasY(page, box, relativeY),
    };
}

export async function routeAnalysis(page, value) {
    await page.route("**/api/v1/nights/*/analysis", (route) =>
        route.fulfill({ json: typeof value === "function" ? value() : value }));
}

export async function openAnalysis(page) {
    await page.goto(NIGHT_URL);
    await expect(page.locator("#demo-label")).toHaveText("演示数据");
    const panel = page.locator("#sleep-analysis-panel");
    await expect(panel).toHaveAttribute("aria-busy", "false");
    return panel;
}

export async function routeStatus(page, key, value) {
    await page.route("**/api/v1/status", async (route) => {
        const response = await route.fetch();
        const payload = await response.json();
        if (value === undefined) delete payload[key];
        else payload[key] = typeof value === "function" ? value() : value;
        await route.fulfill({ response, json: payload });
    });
}

export async function openStatus(page, card) {
    await page.goto("/sleep?view=status");
    await expect(page.locator("#demo-label")).toHaveText("演示数据");
    await expect(page.locator(card)).toBeVisible();
}
