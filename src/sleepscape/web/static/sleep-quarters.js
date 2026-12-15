import { add, el, svgEl } from "./dom.js";

function band(delta) {
    if (delta === 0) return "same";
    const direction = delta > 0 ? "above" : "below";
    return direction + (Math.abs(delta) >= 8 ? " strong" : Math.abs(delta) >= 4 ? " medium" : "");
}

const phases = ["入睡段", "第二段", "第三段", "醒前段"];

function profileChart(days, baseline) {
    // Keep the same vertical scale when switching nights.
    const values = days.flatMap(day => day.sleep_quarters || []).filter(Number.isFinite);
    if (baseline) values.push(...baseline.medians);
    const low = values.length ? Math.floor((Math.min(...values) - 2) / 5) * 5 : 0;
    const high = values.length ? Math.ceil((Math.max(...values) + 2) / 5) * 5 : 20;
    const step = Math.max(5, Math.ceil((high - low) / 25) * 5);
    const ticks = Math.max(2, Math.ceil((high - low) / step));
    const x = i => 60 + i * 80;
    const y = value => 159 - (value - low) * 132 / (ticks * step);
    const svg = svgEl("svg", {viewBox:"0 0 340 195", role:"img"});
    function label(text, left, top, color, size = 12) {
        const node = svgEl("text", {x:left, y:top, fill:color, "font-size":size, "text-anchor":"middle"});
        node.textContent = text;
        svg.append(node);
    }
    function series(points, reference) {
        const color = reference ? "#7888a3" : "#087c77";
        points.forEach((value, i) => {
            if (!Number.isFinite(value)) return;
            if (i && Number.isFinite(points[i-1])) {
                svg.append(svgEl("line", {x1:x(i-1), y1:y(points[i-1]), x2:x(i), y2:y(value),
                    stroke:color, "stroke-width":reference ? 2 : 3,
                    "stroke-dasharray":reference ? "4 5" : "none"}));
            }
        });
        points.forEach((value, i) => {
            if (!Number.isFinite(value)) return;
            svg.append(svgEl("circle", {cx:x(i), cy:y(value), r:reference ? 3 : 4.5,
                fill:reference ? "white" : color, stroke:reference ? color : "white", "stroke-width":2}));
            if (!reference) {
                const below = baseline && value < baseline.medians[i];
                label(value, x(i), y(value) + (below ? 20 : -11), "#085c59", 15);
            }
        });
    }
    function draw(day) {
        const points = day.sleep_quarters || [];
        svg.replaceChildren();
        svg.setAttribute("aria-label", phases.map((name,i) =>
            name + " " + (points[i] ?? "缺测") + (baseline ? "，基准 " + baseline.medians[i] : "")).join("；"));
        for (let i = 0; i <= ticks; i++) {
            const value = low + i * step;
            svg.append(svgEl("line", {x1:26, x2:338, y1:y(value), y2:y(value), stroke:"#e1ebee", "stroke-width":1}));
            label(value, 11, y(value) + 4, "#67798c");
        }
        phases.forEach((name,i) => label(name, x(i), 189, "#4d6176", 13));
        if (baseline) series(baseline.medians, true);
        series(points, false);
        if (!points.some(Number.isFinite)) label("当晚数据不足", 182, 16, "#526779");
    }
    return {svg, draw};
}

export function quarterMap(days, baseline, select) {
    const card = el("section", "card quarter-map");
    const title = el("h2", "", "夜间心率");
    const note = el("p", "quarter-note", baseline
        ? `基准 · ${baseline.start} 至 ${baseline.end}（${baseline.nights} 晚）`
        : "基准不可用，显示各段实际中位数");
    add(card, add(el("div", "quarter-heading"), title, note));
    const detail = el("div", "quarter-detail");
    const date = el("b");
    const chart = profileChart(days, baseline);
    const key = add(el("div", "quarter-key"), el("span", "", "当晚中位数"));
    if (baseline) key.append(el("span", "", "历史基准"));
    add(detail, add(el("div", "quarter-heading"), date, el("small", "", "次/分")),
        key, chart.svg, el("p", "quarter-note", "按睡眠时长等分四段，右侧两段为后半夜。"));
    const comparison = el("div", "quarter-comparison");
    const legend = el("div", "quarter-scale");
    if (baseline) add(legend, el("span", "", "低"), el("i"), el("span", "", "高"));
    add(comparison, add(el("div", "quarter-heading"),
        el("b", "", baseline ? "每日差值 · 次/分" : "每日中位数"), legend));
    const scroll = el("div", "quarter-scroll");
    const header = el("div", "quarter-head");
    function line(labels) {
        return add(el("div", "quarter-line"), ...labels.map(label => el("span", "", label)));
    }
    header.append(line(["醒来日", ...phases]));
    if (baseline) header.append(line(["基准", ...baseline.medians]));
    scroll.append(header);
    const rows = days.map((day, i) => {
        const row = el("button", "quarter-line");
        row.type = "button";
        const label = [day.date];
        row.append(el("span", "", day.date.slice(5)));
        for (let j = 0; j < 4; j++) {
            const value = day.sleep_quarters?.[j];
            const valid = Number.isFinite(value);
            const diff = valid && baseline ? value - baseline.medians[j] : null;
            const text = diff === null ? (valid ? String(value) : "—") : (diff > 0 ? "+" : "") + diff;
            row.append(el("span", diff === null ? "" : band(diff), text));
            label.push(valid ? `${value} 次/分${baseline ? "，差值 " + text : ""}` : "数据不足");
        }
        row.setAttribute("aria-label", label.join("，"));
        row.addEventListener("click", () => select(i));
        return row;
    });
    scroll.append(...[...rows].reverse());
    add(comparison, scroll, el("p", "quarter-note", "点选日期联动查看 · — 表示数据不足"));
    card.append(add(el("div", "quarter-body"), detail, comparison));
    let previous;
    function inspect(index) {
        previous?.removeAttribute("aria-current");
        const row = rows[index];
        row.setAttribute("aria-current", "date");
        previous = row;
        const day = days[index];
        date.textContent = day.date;
        chart.draw(day);
        const y = row.offsetTop;
        if (y < scroll.scrollTop + header.offsetHeight || y + row.offsetHeight > scroll.scrollTop + scroll.clientHeight)
            scroll.scrollTop = y - header.offsetHeight;
    }
    return {card, inspect};
}
