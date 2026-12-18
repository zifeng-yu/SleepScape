/* Physiological trend view coordination; data arrives from the read-only API. */
import { el, add } from "./dom.js";
import { trendPanels } from "./trend-chart.js";

export function trendView(data, signal) {
    const shell = el("div", "trend-view");
    const windowLabel = el(
        "p",
        "trend-window",
        `${data.window.start} — ${data.window.end} · ${data.window.days} 天 · 每日更新`,
    );
    const disclaimer = el("p", "trend-disclaimer", data.disclaimer);
    add(shell, add(el("div", "trend-meta"), windowLabel, disclaimer));
    if (data.segments_state === "not_initialized") {
        shell.append(
            el(
                "p",
                "notice",
                "非运动清醒派生表尚未初始化；其余指标仍可查看。运行 trend-prepare 与 trend-backfill 后补齐。",
            ),
        );
    }
    if (!data.days.length) {
        shell.append(el("p", "empty-state", "当前窗口没有可用记录。"));
        return shell;
    }
    const guide = add(el("details", "trend-guide"),
        el("summary", "", "读图说明"),
        el("p", "trend-note", "箭头比较近 7 日与前 7 日的均值，两周各需至少 4 天且截止日有值。"),
        el("p", "trend-note", "非运动清醒、压力、电量充电和运动负荷只用已结束日计算均值。点选图表或用左右键可联动查看六张图。"),
    );
    shell.append(
        trendPanels(data.days, data.today, signal, data.quarter_baseline, guide),
    );
    return shell;
}
