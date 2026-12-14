import { expect, test } from "@playwright/test";
import { checkDemo } from "./demo.mjs";

test.beforeEach(checkDemo);
const url = "/sleep?view=personal-trend&end=2026-11-09&days=30";

const expand = page => page.locator(".personal-more > summary").click();

test("personal comparison uses the real synthetic projection and shares date selection across plots", async ({ page }) => {
    const methods = [];
    page.on("request", (r) => { if (r.url().includes("/api/")) methods.push(r.method()); });
    await page.setViewportSize({width: 320, height: 840});
    await page.goto(url);
    await expect(page.locator("#demo-label")).toHaveText("演示数据");
    await expect(page.getByRole("heading", {name:"个人趋势对照"})).toBeVisible();
    const chart = page.locator(".thyroid-plot svg");
    await expect(page.locator(".personal-view svg:visible")).toHaveCount(1);
    await expect(page.locator(".personal-card svg")).toHaveCount(0);
    await expect(chart.locator(".overview-event")).toHaveCSS("stroke-dasharray", "4px, 3px");
    await expect(chart).toContainText("FT3");
    await expect(chart).toContainText("FT4");
    await expect(chart).toContainText("睡眠心率");
    await expect(chart).toContainText("静息心率");
    await expect(chart).toContainText("夜间 HRV");
    await expect(chart).not.toContainText("压力");
    for (const width of [1200, 320]) {
        await page.setViewportSize({width,height:840});
        expect((await chart.boundingBox()).height).toBeGreaterThanOrEqual(300);
        await expect.poll(() => chart.locator(".trend-axis").first().evaluate((node) =>
            parseFloat(getComputedStyle(node).fontSize) * node.getScreenCTM().a
        )).toBeGreaterThanOrEqual(13);
        expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    }
    await chart.press("ArrowLeft");
    await expect(page.getByLabel("检验日", {exact:true})).toHaveValue("2026-11-07");
    await expand(page);
    await expect(page.getByLabel("查看日值")).toHaveValue("2026-11-07");
    const cardiac = page.locator(".personal-card").first();
    await expect(page.locator(".personal-card")).toHaveCount(4);
    await expect(page.locator(".overview-band").first()).toBeVisible();
    await expect(page.locator(".trend-overview")).toContainText("历史未跑步日");
    await cardiac.locator("summary").click();
    await expect(cardiac.locator(".personal-readout")).toContainText("2026-11-07");
    await expect(cardiac.getByRole("table", {name:"睡眠平均心率逐日数据"})).toBeVisible();
    await expand(page);
    await expect(page.locator(".personal-view svg:visible")).toHaveCount(1);
    await expand(page);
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
        data.event = null;
        data.event_days = [];
        for (const metric of Object.values(data.metrics)) {
            Object.assign(metric.reference, {median:null, p10:null, p90:null, week_noise:null});
        }
        for (const day of data.days) {
            for (const point of Object.values(day.metrics)) point.position = null;
        }
        await route.fulfill({response, json:data});
    });
    await page.goto("/sleep?view=trend");
    await expect(page.locator(".trend-card")).toHaveCount(4);
    expect(personalCalls).toHaveLength(0);
    await page.goto(url);
    await expect(page.locator(".personal-view .notice")).toContainText("尚无启用");
    await expand(page);
    await expect(page.locator(".overview-point").first()).toBeVisible();
    await expect(page.locator(".overview-band,.overview-event")).toHaveCount(0);
    await expect(page.getByRole("button", {name:"标记前后"})).toHaveCount(0);
    await expect(page.locator(".overview-value").first()).toContainText("无参照");
});

test("overview aligns tracks, shares the selected date, and keeps filtered samples local", async ({ page }) => {
    await page.setViewportSize({width:320,height:840});
    await page.goto(url);
    await expand(page);
    const overview = page.locator(".trend-overview");
    const lanes = overview.locator(".overview-lane");
    const pressure = lanes.last();
    await expect(lanes).toHaveCount(4);
    await expect(pressure.locator(".overview-median")).toHaveCount(2);
    await expect(pressure.locator(".overview-coverage")).toContainText("前 7/7 天");
    await expect(overview.locator(".overview-event")).toHaveCount(4);
    await expect(lanes.first().locator(".overview-lab").first()).toBeVisible();
    const details = page.locator(".personal-card").last().locator(".personal-facts");
    const weeklyText = await details.textContent();
    const graph = pressure.locator("svg");
    await graph.press("ArrowLeft");
    await expect(page.getByLabel("查看日值")).toHaveValue("2026-11-08");
    await expect(page.locator(".personal-readout").first()).toContainText("2026-11-08");
    await expect(overview.locator(".overview-readout")).toContainText("2026-11-08");
    const cursors = await overview.locator(".overview-cursor").evaluateAll(nodes =>
        nodes.map(node => node.getBoundingClientRect().left)
    );
    expect(cursors).toHaveLength(4);
    expect(new Set(cursors).size).toBe(1);
    await overview.getByRole("button", {name:"标记前后"}).click();
    await expect(overview.locator(".overview-intervals")).toContainText("10/30–11/05 → 11/07–11/09");
    await expect(pressure.locator(".overview-coverage")).toContainText("后 3/3 天");
    await expect(lanes.first().locator(".overview-median")).toHaveCount(0);
    await graph.press("Home");
    await expect(page.getByLabel("查看日值")).toHaveValue("2026-10-30");
    await graph.click({position:{x:(await graph.boundingBox()).width-13,y:35}});
    await expect(page.getByLabel("查看日值")).toHaveValue("2026-11-09");
    await overview.getByLabel("仅比较未跑步日").check();
    await expect(pressure.locator(".overview-coverage")).toContainText("背景未知");
    await expect(pressure.locator(".overview-point.excluded").first()).toBeVisible();
    await expect(pressure.locator(".overview-median")).toHaveCount(0);
    await expect(details).toHaveText(weeklyText);
    expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await overview.getByRole("button", {name:"相邻两周"}).click();
    await expect(overview.getByLabel("仅比较未跑步日")).toBeChecked();
    await overview.getByLabel("仅比较未跑步日").uncheck();
    await expect(pressure.locator(".overview-median")).toHaveCount(2);
});

test("full observation weeks distinguish insufficient history from missing recent days", async ({ page }) => {
    await page.route("**/api/v1/personal-trend?*", async route => {
        const response = await route.fetch();
        const data = await response.json();
        const info = data.metrics.stress;
        Object.assign(info,{week_state:"insufficient",week_reason:"history_coverage"});
        Object.assign(info.reference,{week_noise:null,week_windows:1});
        await route.fulfill({response,json:data});
    });
    await page.goto(url);
    await expect(page.locator(".personal-facts").last()).toContainText("两周观测齐全，历史周波动样本不足");
    await expect(page.locator(".personal-facts").first()).toContainText("两周观测未满");
});

test("thyroid observations stay discrete, and inspecting a test date moves the daily cursor", async ({ page }) => {
    await page.setViewportSize({width:320,height:860});
    await page.goto(url);
    const chart = page.locator(".thyroid-plot");
    const dates = page.getByLabel("检验日", {exact:true});
    await expect(chart.locator(".thyroid-dot")).toHaveCount(6);
    await expect(dates).toHaveValue("2026-11-09");
    await dates.selectOption("2026-11-07");
    await expect(page.getByLabel("查看日值")).toHaveValue("2026-11-07");
    await expect(page.locator(".thyroid-results")).toContainText("7 pmol/L");
    await expect(page.locator(".thyroid-results")).toContainText("上限的 1.17 倍");
    await expect(page.locator(".thyroid-context")).toContainText("当日缺测");
    await expect(page.locator(".overview-readout")).toContainText("甲功检查");
    await chart.locator("svg").click({position:{x:110,y:32}});
    await expect(dates).toHaveValue("2026-10-31");
    await expand(page);
    await page.getByLabel("查看日值").selectOption("2026-11-07");
    await expect(dates).toHaveValue("2026-11-07");
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
    await page.getByLabel("截止日期").fill("2026-11-03");
    await expect(chart.locator(".thyroid-dot")).toHaveCount(2);
    await expect(page.locator(".thyroid-panel")).toContainText("只有一次检验");
    await expect(dates).toHaveValue("2026-10-31");
    await expect(page.getByLabel("查看日值")).toHaveValue("2026-10-31");
    await expect(page.locator(".personal-view svg:visible")).toHaveCount(1);
    await expect(chart.locator(".overview-event")).toHaveCount(0);
    await expect(page.getByRole("button", {name:"标记前后"})).toHaveCount(0);
    await page.getByLabel("截止日期").fill("2026-10-28");
    await expect(page.locator(".thyroid-panel")).toContainText("暂无甲功记录");
    await expect(chart.locator(".thyroid-dot")).toHaveCount(0);
    await expect(chart).not.toContainText("FT3");
    await expect(chart).toContainText("静息心率");
    await expect(page.locator(".personal-view svg:visible")).toHaveCount(1);
    await chart.locator("svg").press("ArrowLeft");
    await expect(page.getByLabel("查看日值")).toHaveValue("2026-10-27");
});

test("earlier tests and recent results share a scale without joining separated windows", async ({page}) => {
    await page.route("**/api/v1/personal-trend?*", async route => {
        const response = await route.fetch();
        const data = await response.json();
        data.event_days = data.event_days.slice(0, 2);
        data.event_days.forEach((day, i) => {
            day.date = "2026-09-0" + (i+1);
            day.metrics.resting_hr.rolling = 60;
        });
        data.event.date = "2026-09-02";
        const first = data.thyroid.samples[0];
        first.date = data.event.date;
        first.ft3 = 12;
        first.ft4 = 60;
        const prior = data.metrics.stress.previous;
        Object.assign(prior, {n: 4, outside_display: 3});
        await route.fulfill({response,json:data});
    });
    await page.goto(url);
    const coverage = page.locator(".overview-coverage").last();
    await expect(coverage).toContainText("展示范围外 3");
    await expect(coverage).not.toContainText("缺测");
    const chart = page.locator(".thyroid-plot");
    await expect(chart.locator(".thyroid-dot")).toHaveCount(6);
    const dots = await chart.locator(".thyroid-dot").evaluateAll(nodes =>
        nodes.map(node => Number(node.getAttribute("cy"))));
    const upper = await chart.locator(".thyroid-upper").evaluateAll(nodes =>
        nodes.map(node => Number(node.getAttribute("y1"))));
    expect(upper[1] - dots[3]).toBeCloseTo(2 * (upper[0] - dots[0]));
    await page.getByLabel("检验日", {exact:true}).selectOption("2026-09-02");
    await expect(chart.locator(".thyroid-dot")).toHaveCount(6);
    await expect(page.locator(".personal-readout").first()).toContainText("窗口外");
    const gap = await chart.locator("svg").evaluate(svg => {
        const firstX = Number(svg.querySelector(".thyroid-dot").getAttribute("cx"));
        return [...svg.querySelectorAll("path")].some(path =>
            path.getBBox().x <= firstX && path.getBBox().x + path.getBBox().width > firstX + 1);
    });
    expect(gap).toBe(false);
});

test("missing or invalid labs keep a usable wearable timeline without fabricated test dates", async ({page}) => {
    for (const state of ["not_configured", "invalid"]) {
        await page.route("**/api/v1/personal-trend?*", async route => {
            const response = await route.fetch();
            const data = await response.json();
            data.thyroid = {state, samples:[]};
            for (const [i,day] of data.days.entries()) {
                Object.assign(day.metrics.sleep_avg_hr, {value:60+i, rolling:57+i, rolling_n:7});
            }
            await route.fulfill({response, json:data});
        }, {times:1});
        await page.goto(url);
        const chart = page.locator(".thyroid-plot svg");
        await expect(chart).toBeVisible();
        await expect(chart.locator(".trend-series").first()).toBeVisible();
        await expect(page.getByLabel("检验日", {exact:true})).toHaveCount(0);
        await expect(chart.locator(".thyroid-upper,.thyroid-dot")).toHaveCount(0);
        await expect(page.getByText(/甲功记录暂不可用/)).toHaveCount(state === "invalid" ? 1 : 0);
        await chart.press("ArrowLeft");
        await expect(page.getByLabel("查看日值")).toHaveValue("2026-11-08");
        await expand(page);
        await expect(page.locator(".overview-readout")).toContainText("2026-11-08");
    }
});
