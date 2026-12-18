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

test("hover updates safe readouts with raw and 7-day values", async ({ page }) => {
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

test("calendar ticks and selection stay aligned across all four panels", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 850 });
    await page.route("**/api/v1/trend*", async (route) => {
        const response = await route.fetch();
        const data = await response.json();
        data.days = data.days.slice(-25);
        data.window.start = data.days[0].date;
        data.window.days = data.days.length;
        await route.fulfill({ response, json: data });
    });
    await openTrend(page);
    const picker = page.getByLabel("联动查看日期");
    const days = await picker.locator("option").allTextContents();
    const charts = page.locator(".trend-card svg");
    const plot = page.locator(".trend-plot-area").first();
    await expect(plot).toBeVisible();
    const positions = await page.locator(".trend-plot-area").evaluateAll((areas) =>
        areas.map((area) => [area.getBoundingClientRect().left, area.getBoundingClientRect().width])
    );
    expect(positions).toHaveLength(4);
    for (const position of positions) expect(position).toEqual(positions[0]);
    const ticks = await charts.first().locator(".trend-date").allTextContents();
    expect(ticks.length).toBeGreaterThanOrEqual(3);
    expect(ticks[0]).toBe(days[0].slice(5));
    expect(ticks.at(-1)).toBe(days.at(-1).slice(5));
    const readouts = page.locator(".trend-tooltip b");
    await plot.hover({ position: { x: 2, y: 10 } });
    await expect(readouts).toHaveText(Array(4).fill(days[0]));
    await charts.first().press("ArrowRight");
    await expect(picker).toHaveValue(days[1]);
    await expect(readouts).toHaveText(Array(4).fill(days[1]));
    await picker.selectOption(days.at(-2));
    await expect(readouts).toHaveText(Array(4).fill(days.at(-2)));
    await plot.click({ position: { x: positions[0][1] - 2, y: 30 } });
    await expect(readouts).toHaveText(Array(4).fill(days.at(-1)));
});

test("weekly directions require two eligible windows and never shift past a gap", async ({ page }) => {
    await page.route("**/api/v1/trend*", async (route) => {
        const response = await route.fetch();
        const data = await response.json();
        const days = data.days;
        data.today = days.at(-1).date;
        days.forEach((day, i) => {
            const age = days.length - 1 - i;
            day.sleep_hr = age === 0 ? null : age <= 6 ? 52 : 49;
            day.resting_hr = age <= 3 ? 58 : age <= 6 ? null : 53;
            day.hrv_ms = age === 0 ? 70 : null;
            day.sleep_score = age <= 6 ? 75 : age <= 10 ? null : 80;
            day.stress = age === 0 ? 95 : age <= 7 ? 19 : 21;
        });
        await route.fulfill({ response, json: data });
    });
    await openTrend(page);
    const arrow = (key) => page.locator(`.trend-end-arrow[data-series="${key}"]`);
    for (const key of ["sleep_hr", "hrv_ms", "sleep_score"]) await expect(arrow(key)).toHaveCount(0);
    await expect(arrow("resting_hr")).toHaveAttribute("data-direction", "up");
    await expect(arrow("stress")).toHaveAttribute("data-direction", "down");
    const readings = page.locator(".trend-tooltip-row");
    await expect(readings.filter({ hasText: "压力" })).toContainText("95（7日 —）");
    await expect(readings.filter({ hasText: "睡眠心率" })).toContainText("—（7日 —）");
    const keys = page.locator(".trend-key");
    await expect(keys.filter({ hasText: "静息心率" })).toContainText("前 7/7 · 近 4/7");
    await expect(keys.filter({ hasText: "压力" })).toContainText("前 7/7 · 近 7/7");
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

test("within-night comparison links dates, marks gaps and fits a phone", async ({ page }) => {
    await page.setViewportSize({ width: 375, height: 780 });
    await page.route("**/api/v1/trend*", async route => {
        const response = await route.fetch();
        const data = await response.json();
        data.quarter_baseline = {start:"2024-01-01",end:"2024-01-04",nights:4,medians:[75,73,71,69]};
        data.days.at(-1).sleep_quarters = [84,73,null,65];
        data.days.at(-2).sleep_quarters = [77,77,77,77];
        await route.fulfill({response,json:data});
    });
    await openTrend(page);
    const map = page.locator(".quarter-map");
    const current = map.locator("[aria-current]");
    await expect(current.locator("span")).toHaveText([/\d\d-\d\d/,"+9","0","—","-4"]);
    await expect(current.locator(".above.strong")).toHaveCount(1);
    const graph = map.locator(".quarter-detail svg");
    await expect(graph).toHaveAccessibleName(/第三段 缺测/);
    await expect(graph.locator("circle")).toHaveCount(7);
    await expect(graph.locator('line[stroke-dasharray="none"]')).toHaveCount(1);
    await map.locator("button").nth(1).click();
    await expect(map.locator(".quarter-detail svg")).toContainText("77");
    const picker = page.getByLabel("联动查看日期");
    await expect(map.locator(".quarter-detail")).toContainText(await picker.inputValue());
    await picker.selectOption({index:0});
    await expect(current).toBeInViewport({ratio:0.5});
    expect(await map.evaluate(n => n.scrollWidth <= n.clientWidth)).toBeTruthy();
});

test("sleep bands compare pooled shares, switch threshold and link dates", async ({page})=>{
    await page.route("**/api/v1/trend*",async route=>{
        const response=await route.fetch();
        const data=await response.json();
        data.quarter_baseline={start:"2024-01-01",end:"2024-01-04",nights:4,medians:[75,73,71,69],counts:[100,200,100,100,100,100,50,50]};
        data.days.forEach((day,i)=>day.sleep_band_counts=[10,20,20,40+i%10,20,15,10,5]);
        data.days.at(-1).sleep_band_counts=[5,15,20,60,40,30,20,10];
        data.days.at(-2).sleep_band_counts=null;
        await route.fulfill({response,json:data});
    });
    await openTrend(page);
    const card=page.locator(".sleep-bands");
    await expect(card.locator(".band-summary")).toContainText("50.0%");
    await expect(card.locator(".band-summary")).toContainText("37.5%");
    for(const width of [1280,375]){
        await page.setViewportSize({width,height:900});
        await expect(card.locator(".band-bar").last().locator("i")).toHaveCount(8);
        expect(await card.evaluate(n=>n.scrollWidth<=n.clientWidth)).toBeTruthy();
    }
    await card.locator("select").selectOption({label:"≥80"});
    await expect(card.locator(".band-summary")).toContainText("5.0%");
    await expect(card.locator(".band-reference")).toBeVisible();
    await card.locator(".missing").last().click();
    await expect(card).toContainText("当晚数据不足");
    await card.getByText("最新有效夜").click();
    await expect(card).toContainText("200 个有效点");
    await expect(card.locator(".band-detail")).toContainText(await page.getByLabel("联动查看日期").inputValue());
});

test("trend navigation preserves selection and aligns paired charts on wide screens", async ({ page }) => {
    await page.setViewportSize({width: 1440, height: 900});
    await openTrend(page);
    const plots = page.locator(".trend-plot-area");
    await expect(plots).toHaveCount(4);
    const positions = () => plots.evaluateAll(nodes => nodes.map(n => n.getBoundingClientRect().top));
    const [a,b,c,d] = await positions();
    expect(a).toBe(b);
    expect(c).toBe(d);
    expect(c).toBeGreaterThan(a);
    const picker = page.getByLabel("联动查看日期");
    await picker.selectOption({index: 1});
    const date = await picker.inputValue();
    for (const width of [390, 320]) {
        await page.setViewportSize({width, height: 800});
        await page.getByRole("button", {name:"每日趋势", exact:true}).click();
        await expect(page.locator(".trend-heading")).toBeInViewport();
        await expect(picker).toBeInViewport();
        expect((await positions())[1]).toBeGreaterThan((await positions())[0]);
        expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width);
        await expect(picker).toHaveValue(date);
        await page.getByRole("button", {name:"心率分布", exact:true}).click();
        await expect(page.locator(".sleep-bands h2")).toBeInViewport();
    }
});
