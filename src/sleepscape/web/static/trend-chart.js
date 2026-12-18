import { sleepBands } from "./sleep-bands.js";
import { quarterMap } from "./sleep-quarters.js";
/* Pure daily multi-panel SVG trend chart; safe DOM, no fetch or application state. */
import { el, add, svgEl } from "./dom.js";
import { number as finite, numericText } from "./format.js";

const LEFT = 48;
const RIGHT = 62;
const HEIGHT = 230;
const TOP = 16;

const PANELS = [
    {
        id: "hr",
        title: "心率 (bpm)",
        note: "静息 / 睡眠 / 非运动清醒",
        series: [
            { key: "resting_hr", label: "静息心率", color: "#dc635d", axis: "left" },
            { key: "sleep_hr", label: "睡眠心率", color: "#dd7a21", axis: "left" },
            { key: "nonexercise_hr", label: "非运动清醒", color: "#5b6ee1", axis: "left", fullDay: true },
        ],
    },
    {
        id: "auto",
        title: "自主神经",
        note: "HRV (ms, 左轴) / 压力 (右轴)",
        series: [
            { key: "hrv_ms", label: "HRV", color: "#8067bd", axis: "left" },
            { key: "stress", label: "压力", color: "#b83280", axis: "right", fullDay: true },
        ],
    },
    {
        id: "recovery",
        title: "睡眠恢复 (points)",
        note: "睡眠评分 / 身体电量充电",
        series: [
            { key: "sleep_score", label: "睡眠评分", color: "#0f9d8a", axis: "left" },
            { key: "body_battery_charged", label: "身体电量充电", color: "#bd9445", axis: "left", fullDay: true },
        ],
        context: [{ key: "awake_count", label: "觉醒次数" }],
    },
    {
        id: "load",
        title: "运动负荷",
        note: "日训练负荷 (左轴) / 跑步公里 (右轴)",
        series: [
            { key: "training_load", label: "训练负荷", color: "#6b7280", axis: "left", fullDay: true },
            { key: "run_km", label: "跑步 km", color: "#4694bd", axis: "right", fullDay: true },
        ],
        context: [
            { key: "run_avg_hr", label: "跑步均心" },
            { key: "run_pace", label: "配速 min/km" },
        ],
    },
];

function weekEnding(values, index) {
    const sample = index < 0 ? [] : values.slice(Math.max(0, index - 6), index + 1).filter(finite);
    const mean = sample.length >= 4 ? sample.reduce((sum, v) => sum + v, 0) / sample.length : null;
    return { n: sample.length, mean };
}

// Window boundaries depend on the local calendar, never on the last non-missing value.
function seriesStats(series, days, today) {
    const values = days.map((day) => day[series.key]);
    const end = days.findLastIndex((day) => series.fullDay ? day.date < today : day.date <= today);
    const averages = values.map((v, i) => i <= end && finite(v) ? weekEnding(values, i).mean : null);
    const previous = weekEnding(values, end - 7);
    const recent = weekEnding(values, end);
    let direction = null;
    if (finite(averages[end]) && finite(previous.mean)) {
        const delta = recent.mean - previous.mean;
        direction = delta > 0.5 ? "up" : delta < -0.5 ? "down" : "flat";
    }
    return { ...series, values, averages, end, previous, recent, direction };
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

function axisLabel(text, x, y, anchor = "start") {
    const label = svgEl("text", { x, y, "text-anchor": anchor, class: "trend-axis" });
    label.textContent = text;
    return label;
}

function observeChart(host, signal, draw) {
    const observer = new ResizeObserver(draw);
    observer.observe(host);
    signal?.addEventListener("abort", () => observer.disconnect(), { once: true });
}

function selectDayByKey(event, current, count, select) {
    const last = count - 1;
    const next = { ArrowLeft: current - 1, ArrowRight: current + 1, Home: 0, End: last }[event.key];
    if (!Number.isInteger(next) || last < 0) return;
    event.preventDefault();
    select(Math.max(0, Math.min(last, next)));
}

function drawValueGrid(svg, ticks, yOf, left, right, labelX, format = String) {
    for (const value of ticks) {
        const y = yOf(value);
        svg.append(
            svgEl("line", { x1: left, y1: y, x2: right, y2: y, class: "trend-grid" }),
            axisLabel(format(value), labelX, y + 4, "end"),
        );
    }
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
        if (segment.length === 1) {
            const [[cx, cy]] = segment;
            return svgEl("circle", { class: "trend-series", cx, cy, r: width, fill: color, opacity });
        }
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

function drawDates(svg, days, xOf, width) {
    const last = days.length - 1;
    const spacing = Math.max(1, Math.floor(width / 64));
    const intervals = Math.min(last, spacing, Math.max(2, Math.ceil(last / 7)));
    for (let tick = 0; tick <= intervals; tick++) {
        const index = intervals ? Math.round(tick * last / intervals) : 0;
        const x = xOf(index);
        svg.append(svgEl("line", {
            x1: x, x2: x, y1: TOP, y2: TOP + HEIGHT, class: "trend-grid", opacity: 0.5,
        }));
        const label = axisLabel(days[index].date.slice(5), x, TOP + HEIGHT + 23, "middle");
        label.classList.add("trend-date");
        svg.append(label);
    }
    svg.append(svgEl("line", {
        x1: LEFT, x2: LEFT + width, y1: TOP + HEIGHT, y2: TOP + HEIGHT, class: "trend-axis-line",
    }));
}

function drawArrow(svg, series, xOf, yOf) {
    if (!series.direction) return;
    const x = xOf(series.end);
    const y = yOf(series.averages[series.end]);
    const paths = {
        up: "M 3 3 L 8 -3 L 13 3",
        down: "M 3 -3 L 8 3 L 13 -3",
        flat: "M 4 -4 L 10 0 L 4 4",
    };
    svg.append(svgEl("path", {
        class: "trend-end-arrow", d: paths[series.direction], stroke: series.color,
        transform: `translate(${x} ${y})`, "data-series": series.key, "data-direction": series.direction,
    }));
}

function legendItem(series, days) {
    const item = el("div", "trend-key");
    item.setAttribute("role", "group");
    item.style.setProperty("--series-color", series.color);
    const label = el("span", "", series.label);
    const end = days[series.end]?.date;
    const status = end
        ? `至 ${end.slice(5)} · 前 ${series.previous.n}/7 · 近 ${series.recent.n}/7`
        : "暂无已结束日";
    const note = el("small", "", status);
    const direction = { up: "升高", down: "降低", flat: "基本持平" }[series.direction];
    item.setAttribute("aria-label", `${series.label}，${status}，${direction || "暂不判断方向"}`);
    return add(item, label, note);
}

function buildPanel(cfg, days, today, select, signal) {
    const card = el("section", "card trend-card");
    card.setAttribute("aria-label", cfg.title);
    const svg = svgEl("svg", {
        width: "100%",
        style: `height: ${TOP + HEIGHT + 46}px`,
        role: "slider", tabindex: 0, "aria-valuemin": 1, "aria-valuemax": days.length,
        "aria-label": `${cfg.title}，${cfg.note}。左右键切换四图查看日期`,
    });
    const series = cfg.series.map((item) => seriesStats(item, days, today));
    const axisRange = (axis) => range(series.filter((s) => s.axis === axis).flatMap((s) => s.values));
    const left = axisRange("left");
    const right = series.some((s) => s.axis === "right") ? axisRange("right") : null;
    const scale = (axis, v) => TOP + ((axis.max - v) / (axis.max - axis.min)) * HEIGHT;
    const yLeft = (v) => scale(left, v);
    const yRight = (v) => scale(right, v);

    const title = el("h2", "trend-title", cfg.title);
    const note = el("p", "trend-note", cfg.note);
    const legend = el("div", "trend-legend");
    for (const item of series) legend.append(legendItem(item, days));

    // A persistent reading under each chart remains visible while scrolling on a phone.
    const tooltip = el("div", "trend-tooltip");
    tooltip.setAttribute("role", "group");
    tooltip.setAttribute("aria-label", "趋势详情");
    const date = el("b");
    tooltip.append(date);
    const readings = [...series, ...(cfg.context || [])].map((item) => {
        const row = el("div", "trend-tooltip-row");
        const label = el("span", "", item.label);
        if (item.color) {
            const swatch = el("i", "trend-swatch");
            swatch.style.background = item.color;
            label.prepend(swatch);
        } else {
            row.classList.add("trend-tooltip-context");
        }
        const value = el("span");
        tooltip.append(add(row, label, value));
        return { item, value };
    });
    add(card, title, note, legend, svg, tooltip);

    const cross = svgEl("line", { y1: TOP, y2: TOP + HEIGHT, class: "trend-cross" });
    const overlay = svgEl("rect", {
        class: "trend-plot-area", x: LEFT, y: TOP, height: HEIGHT, fill: "transparent",
    });
    let width = 1;
    let selected = days.length - 1;
    const xOf = (i) => LEFT + (days.length === 1 ? width / 2 : i * width / (days.length - 1));
    function placeCursor() {
        cross.setAttribute("x1", xOf(selected));
        cross.setAttribute("x2", xOf(selected));
    }
    function inspect(index) {
        selected = index;
        placeCursor();
        const day = days[index];
        date.textContent = day.date;
        for (const { item, value } of readings) {
            const raw = finite(day[item.key]) ? day[item.key] : "—";
            value.textContent = item.averages
                ? `${raw}（7日 ${numericText(item.averages[index], 1)}）` : raw;
        }
        svg.setAttribute("aria-valuenow", index + 1);
        svg.setAttribute("aria-valuetext", tooltip.textContent);
    }
    function draw(chartWidth) {
        svg.replaceChildren();
        width = Math.max(1, chartWidth - LEFT - RIGHT);
        drawValueGrid(svg, left.ticks, yLeft, LEFT, LEFT + width, LEFT - 10);
        if (right) {
            for (const value of right.ticks)
                svg.append(axisLabel(value, LEFT + width + 17, yRight(value) + 4));
        }
        drawDates(svg, days, xOf, width);
        for (const item of series) {
            const yOf = item.axis === "right" ? yRight : yLeft;
            svg.append(...pathFor(item.values, xOf, yOf, item.color, 1, 0.4));
            svg.append(...pathFor(item.averages, xOf, yOf, item.color, 2.5, 0.95));
            drawArrow(svg, item, xOf, yOf);
        }
        overlay.setAttribute("width", width);
        placeCursor();
        svg.append(cross, overlay);
    }

    function pick(event) {
        const box = overlay.getBoundingClientRect();
        const ratio = Math.max(0, Math.min(1, (event.clientX - box.left) / box.width));
        select(Math.round(ratio * (days.length - 1)));
    }
    overlay.addEventListener("pointermove", (event) => {
        if (event.pointerType === "mouse") pick(event);
    });
    overlay.addEventListener("click", pick);
    svg.addEventListener("keydown", (event) => selectDayByKey(event, selected, days.length, select));
    observeChart(svg, signal, ([entry]) => {
        if (entry.contentRect.width > 0) draw(entry.contentRect.width);
    });
    return { card, inspect };
}

export function trendPanels(days, today, signal, baseline, guide) {
    const shell = el("div", "trend-panels");
    if (!days.length) return shell;
    const picker = el("select");
    days.forEach((day) => picker.add(new Option(day.date, day.date)));
    const toolbar = el("div", "trend-toolbar");
    const nav = el("nav", "trend-jump");
    nav.setAttribute("aria-label", "趋势图导航");
    add(toolbar, nav, add(el("label", "trend-picker", "联动查看日期"), picker));
    shell.append(toolbar);
    const panels = PANELS.map((cfg) => buildPanel(cfg, days, today, select, signal));
    panels.unshift(quarterMap(days, baseline, select), sleepBands(days, baseline, select));
    const grid = el("div", "trend-daily");
    const heading = add(el("div", "trend-heading"), el("h2", "", "每日趋势"),
        el("span", "trend-lines", "细线为每日值 · 粗线为 7 日均值"), guide);
    shell.append(panels[0].card, panels[1].card, heading, grid);
    grid.append(...panels.slice(2).map((panel) => panel.card));
    for (const [name, target] of [["夜间心率", panels[0].card], ["心率分布", panels[1].card], ["每日趋势", heading]]) {
        const button = el("button", "", name);
        button.type = "button";
        target.tabIndex = -1;
        button.addEventListener("click", () => {
            target.focus({ preventScroll: true });
            target.scrollIntoView({ block: "start" });
        });
        nav.append(button);
    }
    function select(index) {
        picker.selectedIndex = index;
        for (const panel of panels) panel.inspect(index);
    }
    picker.addEventListener("change", () => select(picker.selectedIndex));
    select(days.length - 1);
    return shell;
}
