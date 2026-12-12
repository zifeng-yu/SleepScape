/* Private measurements are sparse observations. Only Garmin medians form lines. */
import { add, el, svgEl } from "./dom.js";
import { numericText } from "./format.js";
import { axisLabel, pathFor, range } from "./trend-chart.js";

const measurements = [
    ["ft3", "FT3", "倍"],
    ["ft4", "FT4", "倍"],
];
const wearables = [
    ["sleep_avg_hr", "睡眠心率", "次/分"],
    ["resting_hr", "静息心率", "次/分"],
    ["hrv_ms", "夜间 HRV", "毫秒"],
];
const LEFT = 108;
const RIGHT = 13;
const DAY = 86400000;

function resultText(sample, key) {
    if (sample[key] == null) return "未提供";
    const unit = sample[key + "_unit"] || "单位未提供";
    const band = sample[key + "_range"];
    const ref = band ? "参考 " + band.join("–") + " · 上限的 " +
        numericText(sample[key] / band[1], 2) + " 倍" : "参考范围未提供";
    return sample[key] + " " + unit + " · " + ref;
}

function inspection(sample) {
    const summary = el("div", "thyroid-results");
    for (const [key, label] of measurements) {
        summary.append(add(el("div"), el("strong", "", label), resultText(sample, key)));
    }
    const wearable = el("div", "thyroid-context");
    for (const [key, label, unit] of wearables) {
        const {median, n, observed} = sample.context[key];
        let text = observed ? "样本不足" : "当日缺测";
        if (Number.isFinite(median)) text = numericText(median, 1) + " " + unit;
        wearable.append(el("span", "", label + " " + text + "（" + n + "/7）"));
    }
    return add(summary, wearable);
}

// Keep a break between disjoint windows without expanding a long gap into daily objects.
function timelineDays(data, firstTest) {
    if (firstTest >= data.window.start) return data.days;
    const days = data.event_days.filter(d => d.date < data.window.start);
    const next = Date.parse(days.at(-1).date) + DAY;
    if (next < Date.parse(data.window.start)) days.push({date:new Date(next).toISOString().slice(0,10)});
    return days.concat(data.days);
}

function drawTimeline(svg, width, days, byDate, selected) {
    const left = LEFT, right = width - RIGHT, stride = 60;
    const start = Date.parse(days[0].date);
    const duration = (Date.parse(days.at(-1).date) - start) / DAY;
    const offset = d => duration ? left + (right - left) * d / duration : (left + right) / 2;
    const x = i => offset((Date.parse(days[i].date) - start) / DAY);
    const rows = [...measurements, ...wearables];
    const bottom = rows.length * stride;
    svg.setAttribute("viewBox", "0 0 " + width + " " + (bottom + 26));
    svg.replaceChildren();
    const ticks = Math.min(duration, 9, Math.max(1, Math.floor((right - left) / 85)));
    for (let n = 0; n <= ticks; n++) {
        const d = ticks ? Math.round(n * duration / ticks) : 0;
        const align = ticks && n === ticks ? "end" : ticks && !n ? "start" : "middle";
        const date = new Date(start + d * DAY).toISOString().slice(0,10);
        svg.append(axisLabel(date.slice(5), offset(d), bottom + 18, align));
    }
    days.forEach((day, i) => {
        if (!byDate.has(day.date)) return;
        svg.append(svgEl("line", {
            x1:x(i), x2:x(i), y1:4, y2:bottom, class:day.date === selected ? "thyroid-active" : "trend-grid",
        }));
    });
    const results = measurements.map(([key]) => days.map(day => {
        const sample = byDate.get(day.date);
        const upper = sample?.[key + "_range"]?.[1];
        return upper ? sample[key] / upper : null;
    }));
    const labScale = range([1, ...results.flat()]);
    rows.forEach(([key, title, unit], index) => {
        const lab = index < measurements.length;
        const values = lab ? results[index] : days.map(day => day.metrics?.[key].rolling ?? null);
        const top = index * stride;
        svg.append(axisLabel(title, 0, top + 24), axisLabel(unit, 0, top + 43));
        if (!values.some(Number.isFinite)) {
            svg.append(axisLabel(lab ? "无可比参考值" : "暂无中位数", left, top + 34));
            return;
        }
        const scale = lab ? labScale : range(values);
        const y = v => top + 49 - 40 * (v - scale.min) / (scale.max - scale.min);
        const labels = lab ? [1] : [scale.ticks[0], scale.ticks.at(-1)];
        for (const tick of new Set(labels)) {
            if (!Number.isFinite(tick)) continue;
            svg.append(axisLabel(numericText(tick, 1), left-8, y(tick)+4, "end"),
                svgEl("line", {x1:left,x2:right,y1:y(tick),y2:y(tick),class:lab?"thyroid-upper":"trend-grid"}));
        }
        if (!lab) svg.append(...pathFor(values, x, y, "#11796d", 2, 1));
        values.forEach((v,i) => {
            const date = days[i].date;
            if (!Number.isFinite(v) || !byDate.has(date)) return;
            const dot = svgEl("circle", {
                class:lab ? "thyroid-dot":"thyroid-pair", cx:x(i), cy:y(v), r:date===selected ? 4.5 : 3,
            });
            const label = lab ? resultText(byDate.get(date),key) : numericText(v,1)+" "+unit;
            dot.append(add(svgEl("title"), date+" · "+title+" "+label));
            svg.append(dot);
        });
    });
}

export function thyroidPanel(data, signal, selectDate) {
    const source = data.thyroid;
    if (!source || source.state === "not_configured") return null;
    const section = el("section", "card thyroid-panel");
    const header = add(el("div","overview-heading"), el("h2","","甲功与同期观测"));
    section.append(header);
    if (source.state !== "available" || !source.samples.length) {
        const message = source.state === "available"
            ? "所选日期范围和标记窗口内暂无甲功记录。"
            : "甲功记录暂不可用，请核对私有文件的格式与权限。";
        section.append(el("p","personal-caption",message));
        return {section};
    }
    const byDate = new Map(source.samples.map(s => [s.date,s]));
    const picker = el("select");
    picker.setAttribute("aria-label", "检验日");
    for (const sample of source.samples) picker.add(new Option(sample.date, sample.date));
    picker.value = source.samples.at(-1).date;
    header.append(add(el("label","thyroid-picker"),"检验日 ",picker));
    const values = el("div");
    values.setAttribute("aria-live","polite");
    const chart = svgEl("svg", {
        role:"img", "aria-label":"FT3 和 FT4 按各自参考上限折算的检验点，以及同一时间轴上的睡眠心率、静息心率、夜间 HRV 七日中位数",
    });
    const host = add(el("div","thyroid-plot"),chart);
    const caption = el("p","personal-caption");
    add(section,values,host,caption);
    const days = timelineDays(data,source.samples[0].date);
    function draw() {
        if (host.clientWidth > 130) drawTimeline(chart,host.clientWidth,days,byDate,picker.value);
    }
    function update() {
        const sample = byDate.get(picker.value);
        values.replaceChildren(inspection(sample));
        const note = byDate.size === 1 ? "此图只有一次检验，暂无法比较甲功变化。" : "";
        const span = days === data.days ? "" : "含标记窗口，未覆盖时段留空。";
        caption.textContent = span +
            "甲功圆点共用倍数刻度，虚线为各次报告参考上限。缺少参考范围时仅列原值。" +
            "心率和 HRV 使用截至当日的 7 日中位数，包含跑步日。" + note;
        draw();
    }
    function inspect(date) {
        if (!byDate.has(date)) return;
        picker.value = date;
        update();
    }
    picker.addEventListener("change", () => selectDate(picker.value));
    chart.addEventListener("click", event => {
        const box = chart.getBoundingClientRect();
        const fraction = (event.clientX - box.left - LEFT) / (box.width - LEFT - RIGHT);
        const start = Date.parse(days[0].date);
        const time = start + fraction * (Date.parse(days.at(-1).date) - start);
        let nearest = Infinity;
        let date = picker.value;
        for (const day of byDate.values()) {
            const distance = Math.abs(time - Date.parse(day.date));
            if (distance < nearest) {
                nearest = distance;
                date = day.date;
            }
        }
        selectDate(date);
    });
    update();
    const observer = new ResizeObserver(draw);
    observer.observe(host);
    signal.addEventListener("abort", () => observer.disconnect(), {once:true});
    return {section, inspect};
}
