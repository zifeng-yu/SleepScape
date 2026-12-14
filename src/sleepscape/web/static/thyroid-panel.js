/* Private measurements are sparse observations. Only Garmin medians form lines. */
import { add, el, svgEl } from "./dom.js";
import { numericText } from "./format.js";
import { axisLabel, observeChart, pathFor, range, selectDayByKey } from "./trend-chart.js";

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

function inspection(sample, hasTests) {
    const summary = el("div", "thyroid-results");
    if (hasTests) {
        for (const [key, label] of measurements) {
            summary.append(add(el("div"), el("strong", "", label), resultText(sample, key)));
        }
    }
    const wearable = el("div", "thyroid-context");
    for (const [key, label, unit] of wearables) {
        const point = sample.metrics?.[key];
        const {median, n, observed} = hasTests ? sample.context[key] : {
            median: point.rolling, n: point.rolling_n, observed: Number.isFinite(point.value),
        };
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

function drawTimeline(svg, width, days, byDate, selected, marker) {
    const left = LEFT, right = width - RIGHT, stride = 60;
    const start = Date.parse(days[0].date);
    const duration = (Date.parse(days.at(-1).date) - start) / DAY;
    const offset = d => duration ? left + (right - left) * d / duration : (left + right) / 2;
    const x = i => offset((Date.parse(days[i].date) - start) / DAY);
    const labs = byDate.size ? measurements : [];
    const rows = [...labs, ...wearables];
    const bottom = rows.length * stride;
    svg.setAttribute("viewBox", "0 0 " + width + " " + (bottom + 26));
    svg.style.height = (bottom + 26) + "px";
    svg.replaceChildren();
    const ticks = Math.min(duration, 9, Math.max(1, Math.floor((right - left) / 85)));
    for (let n = 0; n <= ticks; n++) {
        const d = ticks ? Math.round(n * duration / ticks) : 0;
        const align = ticks && n === ticks ? "end" : ticks && !n ? "start" : "middle";
        const date = new Date(start + d * DAY).toISOString().slice(0,10);
        svg.append(axisLabel(date.slice(5), offset(d), bottom + 18, align));
    }
    days.forEach((day, i) => {
        if (byDate.has(day.date) || day.date === selected) {
            svg.append(svgEl("line", {
                x1:x(i), x2:x(i), y1:4, y2:bottom, class:day.date === selected ? "thyroid-active" : "trend-grid",
            }));
        }
        if (day.date === marker?.date) {
            svg.append(svgEl("line", {x1:x(i), x2:x(i), y1:2, y2:bottom, class:"overview-event"}));
        }
    });
    const results = labs.map(([key]) => days.map(day => {
        const sample = byDate.get(day.date);
        const upper = sample?.[key + "_range"]?.[1];
        return upper ? sample[key] / upper : null;
    }));
    const labScale = range([1, ...results.flat()]);
    rows.forEach(([key, title, unit], index) => {
        const lab = index < labs.length;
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
            if (!Number.isFinite(v) || (!byDate.has(date) && date !== selected)) return;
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
    const samples = source?.state === "available" ? source.samples : [];
    const byDate = new Map(samples.map(sample => [sample.date, sample]));
    const hasTests = byDate.size > 0;
    const section = el("section", "card thyroid-panel");
    const title = hasTests ? "甲功与同期观测" : "心率与夜间 HRV";
    const header = add(el("div","overview-heading"), el("h2","",title));
    section.append(header);
    const days = hasTests ? timelineDays(data, samples[0].date) : data.days;
    const choices = hasTests ? samples : days;
    const picker = el("select");
    if (hasTests) {
        picker.setAttribute("aria-label", "检验日");
        for (const sample of samples) picker.add(new Option(sample.date, sample.date));
        picker.addEventListener("change", () => selectDate(picker.value));
        header.append(add(el("label","thyroid-picker"),"检验日 ",picker));
    } else if (source?.state === "invalid" || source?.state === "available") {
        section.append(el("p", "personal-caption", source.state === "invalid"
            ? "甲功记录暂不可用，请核对私有文件的格式与权限。"
            : "所选日期范围和标记窗口内暂无甲功记录。"));
    }
    const values = el("div");
    values.setAttribute("aria-live","polite");
    const chart = svgEl("svg", {
        role:"group", tabindex:0,
        "aria-label": (hasTests ? "FT3 和 FT4 相对参考上限的检验点，" : "") +
            "睡眠心率、静息心率、夜间 HRV 七日中位数。左右键切换" + (hasTests ? "检验日" : "日期"),
    });
    const host = add(el("div","thyroid-plot"),chart);
    const legend = el("div","personal-legend");
    if (hasTests) legend.append(el("span","key-lab","甲功检验"), el("span","key-upper","参考上限"));
    legend.append(el("span","key-roll","心率与 HRV 的 7 日中位数"));
    const marker = days.some(day => day.date === data.event?.date) ? data.event : null;
    if (marker) legend.append(el("span","key-event",marker.date + " " + marker.label));
    const notes = [];
    if (byDate.size === 1) notes.push("只有一次检验，暂无法比较甲功变化。");
    if (hasTests) notes.push("FT3、FT4 均按各自参考上限的倍数绘制，缺少范围时只列原值。");
    if (days !== data.days) notes.push("含标记窗口，未覆盖时段留空。");
    notes.push("心率和 HRV 包含跑步日，括号内为 7 天中的有效天数。");
    add(section, legend, host, values, el("p","personal-caption",notes.join("")));
    let selected;
    function draw() {
        if (host.clientWidth > 130) drawTimeline(chart,host.clientWidth,days,byDate,selected,marker);
    }
    function inspect(date) {
        if (hasTests && !byDate.has(date)) return;
        selected = date;
        const sample = hasTests ? byDate.get(date) : days.find(day => day.date === date);
        if (hasTests) picker.value = date;
        values.replaceChildren(sample ? inspection(sample, hasTests) : el("p","","所选日期在图外。"));
        chart.setAttribute("aria-description",date);
        draw();
    }
    chart.addEventListener("keydown", event => {
        const index = choices.findIndex(day => day.date === selected);
        selectDayByKey(event, index, choices.length, i => selectDate(choices[i].date));
    });
    chart.addEventListener("click", event => {
        const box = chart.getBoundingClientRect();
        const fraction = (event.clientX - box.left - LEFT) / (box.width - LEFT - RIGHT);
        const start = Date.parse(days[0].date);
        const time = start + fraction * (Date.parse(days.at(-1).date) - start);
        let nearest = Infinity;
        let date = selected;
        for (const day of choices) {
            const distance = Math.abs(time - Date.parse(day.date));
            if (distance < nearest) {
                nearest = distance;
                date = day.date;
            }
        }
        selectDate(date);
    });

    observeChart(host, signal, draw);
    return {section, header, latestTest: samples.at(-1)?.date, inspect};
}
