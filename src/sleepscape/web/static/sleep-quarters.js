import { add, el } from "./dom.js";

function band(delta) {
    if (delta === 0) return "same";
    const direction = delta > 0 ? "above" : "below";
    return direction + (Math.abs(delta) >= 8 ? " strong" : Math.abs(delta) >= 4 ? " medium" : "");
}

export function quarterMap(days, baseline, select) {
    const card = el("section", "card quarter-map");
    const title = el("h2", "", "夜间心率 · 四段对照");
    const note = el("p", "trend-note", baseline
        ? `历史基准   ${baseline.start} 至 ${baseline.end} · ${baseline.nights} 晚`
        : "历史基准不可用，显示各段实际中位数。");
    add(card, title, note);
    const legend = el("div", "quarter-key");
    if (baseline) add(legend, el("span", "below medium", "− 低于基准"),
        el("span", "same", "0 持平"), el("span", "above medium", "+ 高于基准"));
    legend.append(el("span", "", "— 数据不足"));
    const detail = el("div", "quarter-detail");
    const scroll = el("div", "quarter-scroll");
    const header = el("div", "quarter-head");
    function line(labels) {
        return add(el("div", "quarter-line"), ...labels.map(label => el("span", "", label)));
    }
    header.append(line(["醒来日", "入睡段", "第二段", "第三段", "醒前段"]));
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
    add(card, el("p", "trend-note", "从入睡到醒来等分四段，右两列为后半夜。每格单位为次/分。"),
        legend, detail, scroll, el("p", "trend-note", "上下滚动查看更多日期，点选一行联动下方折线图。"));
    let previous;
    function inspect(index) {
        previous?.removeAttribute("aria-current");
        const row = rows[index];
        row.setAttribute("aria-current", "date");
        previous = row;
        const day = days[index];
        detail.replaceChildren(line([day.date.slice(5), ...Array.from({length:4}, (_, j) =>
            day.sleep_quarters?.[j] ?? "—")]));
        detail.prepend(el("small", "", `${day.date} · 各段实际心率中位数`));
        const y = row.offsetTop;
        if (y < scroll.scrollTop + header.offsetHeight || y + row.offsetHeight > scroll.scrollTop + scroll.clientHeight)
            scroll.scrollTop = y - header.offsetHeight;
    }
    return {card, inspect};
}
