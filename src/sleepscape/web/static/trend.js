/* Physiological trend view coordination; data arrives from the read-only API. */
import { el, add } from "./dom.js";
import { trendPanels } from "./trend-chart.js";

export function trendView(data) {
    const shell = el("div", "trend-view");
    const windowLabel = el(
        "p",
        "trend-window",
        `${data.window.start} — ${data.window.end} · ${data.window.days} 天 · 每日更新`,
    );
    const disclaimer = el("p", "trend-disclaimer", data.disclaimer);
    add(shell, windowLabel, disclaimer);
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
    shell.append(trendPanels(data.days));
    return shell;
}
