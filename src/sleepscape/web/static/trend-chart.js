/* Pure daily multi-panel SVG trend chart; safe DOM, no fetch or application state. */
import { el, add } from "./dom.js";
import { text } from "./format.js";

const NS = "http://www.w3.org/2000/svg";
const LEFT = 72;
const WIDTH = 1336;
const HEIGHT = 230;
const TOP = 84;

const PANELS = [
    {
        id: "hr",
        title: "心率 (bpm)",
        note: "静息 / 睡眠 / 非运动清醒",
        series: [
            { key: "resting_hr", label: "静息心率", color: "#dc635d", axis: "left" },
            { key: "sleep_hr", label: "睡眠心率", color: "#dd7a21", axis: "left" },
            { key: "nonexercise_hr", label: "非运动清醒", color: "#5b6ee1", axis: "left" },
        ],
    },
    {
        id: "auto",
        title: "自主神经",
        note: "HRV (ms, 左轴) / 压力 (右轴)",
        series: [
            { key: "hrv_ms", label: "HRV", color: "#8067bd", axis: "left" },
            { key: "stress", label: "压力", color: "#b83280", axis: "right" },
        ],
    },
    {
        id: "recovery",
        title: "睡眠恢复 (points)",
        note: "睡眠评分 / 身体电量充电",
        series: [
            { key: "sleep_score", label: "睡眠评分", color: "#0f9d8a", axis: "left" },
            { key: "body_battery_charged", label: "身体电量充电", color: "#bd9445", axis: "left" },
        ],
        context: [{ key: "awake_count", label: "觉醒次数" }],
    },
    {
        id: "load",
        title: "运动负荷",
        note: "日训练负荷 (左轴) / 跑步公里 (右轴)",
        series: [
            { key: "training_load", label: "训练负荷", color: "#6b7280", axis: "left" },
            { key: "run_km", label: "跑步 km", color: "#4694bd", axis: "right" },
        ],
        context: [
            { key: "run_avg_hr", label: "跑步均心" },
            { key: "run_pace", label: "配速 min/km" },
        ],
    },
];

function svgEl(tag, attrs = {}) {
    const node = document.createElementNS(NS, tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
    return node;
}

function finite(value) {
    return typeof value === "number" && Number.isFinite(value);
}

function movingAverage(values, window = 7) {
    return values.map((_, index) => {
        const sample = values.slice(Math.max(0, index - window + 1), index + 1).filter(finite);
        if (!sample.length) return null;
        return Math.round((sample.reduce((sum, value) => sum + value, 0) / sample.length) * 10) / 10;
    });
}

function trendStat(values) {
    const ma = movingAverage(values);
    let end = null;
    let endIndex = -1;
    for (let i = ma.length - 1; i >= 0; i--) {
        if (finite(ma[i])) {
            end = ma[i];
            endIndex = i;
            break;
        }
    }
    if (end === null) return { delta: null, dir: "flat", endIndex: -1 };
    let base = end;
    for (let i = Math.max(0, endIndex - 7); i >= 0; i--) {
        if (finite(ma[i])) {
            base = ma[i];
            break;
        }
    }
    const delta = Math.round((end - base) * 10) / 10;
    const dir = delta > 0.5 ? "up" : delta < -0.5 ? "down" : "flat";
    return { delta, dir, endIndex };
}

function range(values) {
    const present = values.filter(finite);
    if (!present.length) return { min: 0, max: 1, ticks: [0, 1] };
    const low0 = Math.min(...present);
    const high0 = Math.max(...present);
    const padding = Math.max(0.5, (high0 - low0) * 0.06);
    let low = low0 - padding;
    const high = high0 + padding;
    if (present.every((value) => value >= 0)) low = Math.max(0, low);
    const span = Math.max(high - low, 1);
    const magnitude = 10 ** Math.floor(Math.log10(span / 4));
    const normalized = span / 4 / magnitude;
    const step = ([1, 2, 2.5, 5, 10].find((s) => s >= normalized) || 10) * magnitude;
    const ticks = [];
    for (let value = Math.ceil(low / step) * step; value <= high + step / 100; value += step) {
        ticks.push(Math.round(value * 100) / 100);
    }
    return { min: low, max: high > low ? high : low + step, ticks };
}

function pathFor(values, xOf, yOf, color, width, opacity) {
    const fragments = [];
    let current = [];
    values.forEach((value, index) => {
        if (!finite(value)) {
            if (current.length) fragments.push(current);
            current = [];
            return;
        }
        current.push([xOf(index), yOf(value)]);
    });
    if (current.length) fragments.push(current);
    return fragments.map((segment) => {
        const d = "M " + segment.map(([x, y]) => `${x.toFixed(1)} ${y.toFixed(1)}`).join(" L ");
        return svgEl("path", {
            class: "trend-series",
            fill: "none",
            stroke: color,
            "stroke-width": width,
            opacity,
            "stroke-linecap": "round",
            "stroke-linejoin": "round",
            d,
        });
    });
}

function buildPanel(cfg, days, xOf, dateOf) {
    const card = el("section", "card trend-card");
    card.setAttribute("aria-label", cfg.title);
    const svg = svgEl("svg", {
        viewBox: `0 0 1440 ${TOP + HEIGHT + 46}`,
        width: 1440,
        height: TOP + HEIGHT + 46,
        role: "img",
        "aria-label": `${cfg.title}，${cfg.note}。细线为每日值，粗线为7日移动平均；缺失留空。`,
    });
    const leftValues = [];
    const rightValues = [];
    for (const series of cfg.series) {
        const values = days.map((day) => day[series.key]);
        (series.axis === "right" ? rightValues : leftValues).push(...values);
    }
    const left = range(leftValues);
    const right = cfg.series.some((series) => series.axis === "right") ? range(rightValues) : null;
    const yLeft = (value) => TOP + ((left.max - value) / (left.max - left.min)) * HEIGHT;
    const yRight = right
        ? (value) => TOP + ((right.max - value) / (right.max - right.min)) * HEIGHT
        : yLeft;

    svg.append(svgEl("rect", { x: 0, y: 0, width: 1440, height: TOP + HEIGHT + 46, fill: "#ffffff" }));
    const title = svgEl("text", { x: LEFT, y: 28, class: "trend-title" });
    title.textContent = cfg.title;
    const note = svgEl("text", { x: LEFT, y: 48, class: "trend-note" });
    note.textContent = `${cfg.note} · 细线每日值，粗线7日移动平均 · 线端箭头=近7日vs前7日均值变化`;
    svg.append(title, note);

    const offsets = cfg.series.length >= 3 ? [LEFT, 330, 590] : [LEFT, 330];
    cfg.series.forEach((series, index) => {
        const x0 = offsets[index] ?? LEFT + index * 260;
        svg.append(svgEl("line", { x1: x0, y1: TOP - 18, x2: x0 + 22, y2: TOP - 18, stroke: series.color, "stroke-width": 2 }));
        const label = svgEl("text", { x: x0 + 28, y: TOP - 14, class: "trend-legend" });
        label.textContent = series.label;
        svg.append(label);
    });

    for (const value of left.ticks) {
        const y = yLeft(value);
        svg.append(svgEl("line", { x1: LEFT, y1: y, x2: LEFT + WIDTH, y2: y, class: "trend-grid" }));
        const tick = svgEl("text", { x: LEFT - 10, y: y + 4, "text-anchor": "end", class: "trend-axis" });
        tick.textContent = String(value);
        svg.append(tick);
    }
    if (right) {
        for (const value of right.ticks) {
            const y = yRight(value);
            const tick = svgEl("text", { x: LEFT + WIDTH + 10, y: y + 4, class: "trend-axis" });
            tick.textContent = String(value);
            svg.append(tick);
        }
    }

    const monthTicks = [];
    if (days.length) {
        const first = new Date(`${days[0].date}T00:00:00Z`);
        const last = new Date(`${days[days.length - 1].date}T00:00:00Z`);
        const cursor = new Date(Date.UTC(first.getUTCFullYear(), first.getUTCMonth(), 1));
        while (cursor <= last) {
            const iso = cursor.toISOString().slice(0, 10);
            const index = days.findIndex((day) => day.date === iso);
            if (index >= 0) monthTicks.push(index);
            cursor.setUTCMonth(cursor.getUTCMonth() + 1);
        }
    }
    for (const index of monthTicks) {
        const x = xOf(index);
        svg.append(svgEl("line", { x1: x, y1: TOP, x2: x, y2: TOP + HEIGHT, class: "trend-grid", opacity: 0.5 }));
        const label = svgEl("text", {
            x,
            y: TOP + HEIGHT + 20,
            "text-anchor": index === 0 ? "start" : "middle",
            class: "trend-axis",
        });
        label.textContent = dateOf(index).slice(5);
        svg.append(label);
    }
    svg.append(svgEl("line", { x1: LEFT, y1: TOP + HEIGHT, x2: LEFT + WIDTH, y2: TOP + HEIGHT, class: "trend-axis-line" }));

    const averages = {};
    for (const series of cfg.series) {
        const values = days.map((day) => day[series.key]);
        averages[series.key] = movingAverage(values);
        const yOf = series.axis === "right" ? yRight : yLeft;
        svg.append(...pathFor(values, xOf, yOf, series.color, 1, 0.35));
        svg.append(...pathFor(averages[series.key], xOf, yOf, series.color, 2, 0.95));
        const stat = trendStat(values);
        if (stat.endIndex >= 0) {
            const x = xOf(stat.endIndex);
            const y = yOf(averages[series.key][stat.endIndex]);
            const d =
                stat.dir === "up"
                    ? `M ${x + 3} ${y + 3} L ${x + 8} ${y - 3} L ${x + 13} ${y + 3}`
                    : stat.dir === "down"
                      ? `M ${x + 3} ${y - 3} L ${x + 8} ${y + 3} L ${x + 13} ${y - 3}`
                      : `M ${x + 4} ${y - 4} L ${x + 10} ${y} L ${x + 4} ${y + 4}`;
            svg.append(svgEl("path", { class: "trend-end-arrow", d, stroke: series.color }));
        }
    }

    const cross = svgEl("line", { x1: 0, y1: TOP, x2: 0, y2: TOP + HEIGHT, class: "trend-cross", style: "display:none" });
    const overlay = svgEl("rect", { x: LEFT, y: TOP, width: WIDTH, height: HEIGHT, fill: "transparent", style: "cursor:crosshair" });
    svg.append(cross, overlay);
    const tooltip = el("div", "trend-tooltip");
    tooltip.hidden = true;
    tooltip.setAttribute("role", "region");
    tooltip.setAttribute("aria-label", "趋势详情");
    add(card, svg, tooltip);

    function hide() {
        cross.style.display = "none";
        tooltip.hidden = true;
    }
    function showAt(clientX, clientY) {
        const point = svg.createSVGPoint();
        point.x = clientX;
        point.y = clientY;
        const local = point.matrixTransform(svg.getScreenCTM().inverse());
        if (local.x < LEFT - 8 || local.x > LEFT + WIDTH + 8 || local.y < TOP - 8 || local.y > TOP + HEIGHT + 8) {
            hide();
            return;
        }
        const ratio = Math.max(0, Math.min(1, (local.x - LEFT) / WIDTH));
        const index = Math.round(ratio * (days.length - 1));
        const day = days[index];
        if (!day) return hide();
        const x = xOf(index);
        cross.setAttribute("x1", x);
        cross.setAttribute("x2", x);
        cross.style.display = "";
        tooltip.replaceChildren(el("b", "", day.date));
        for (const series of cfg.series) {
            const raw = day[series.key];
            const avg = averages[series.key][index];
            const row = el("div", "trend-tooltip-row");
            const label = el("span");
            const swatch = el("i", "trend-swatch");
            swatch.style.background = series.color;
            label.append(swatch, document.createTextNode(series.label));
            const value = el("span", "", `${finite(raw) ? raw : "—"}（7日 ${finite(avg) ? avg : "—"}）`);
            add(row, label, value);
            tooltip.append(row);
        }
        for (const item of cfg.context || []) {
            const row = el("div", "trend-tooltip-row trend-tooltip-context");
            add(
                row,
                el("span", "", item.label),
                el("span", "", finite(day[item.key]) ? day[item.key] : "—"),
            );
            tooltip.append(row);
        }
        tooltip.hidden = false;
        const box = svg.getBoundingClientRect();
        const cardBox = card.getBoundingClientRect();
        const scale = box.width / 1440;
        let left = box.left - cardBox.left + x * scale;
        left = Math.max(120, Math.min(card.clientWidth - 120, left));
        const pointerY = clientY - cardBox.top;
        const tipHeight = tooltip.offsetHeight;
        const below = pointerY - tipHeight - 14 < 60;
        tooltip.style.transform = below ? "translate(-50%, 0)" : "translate(-50%, -100%)";
        let top = below ? pointerY + 16 : pointerY - 14;
        top = Math.max(8, Math.min(card.clientHeight - tipHeight - 8, top));
        tooltip.style.left = `${left}px`;
        tooltip.style.top = `${top}px`;
    }
    overlay.addEventListener("pointermove", (event) => showAt(event.clientX, event.clientY));
    overlay.addEventListener("pointerleave", hide);
    return card;
}

export function trendPanels(days) {
    const shell = el("div", "trend-panels");
    if (!days.length) return shell;
    const xOf = (index) => LEFT + (days.length === 1 ? WIDTH / 2 : (index / (days.length - 1)) * WIDTH);
    const dateOf = (index) => days[index]?.date || "";
    for (const cfg of PANELS) shell.append(buildPanel(cfg, days, xOf, dateOf));
    return shell;
}

export { PANELS };
