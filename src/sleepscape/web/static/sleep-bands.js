import { add, el } from "./dom.js";

const labels = ["<50", "50–55", "56–59", "60–64", "65–69", "70–74", "75–79", "≥80"];
const colors = ["#365594","#438cc0","#51b7b4","#acdccc","#f2cc78","#ed965e","#d45b52","#8c365e"];
const modes = ["全部区间","≤55","≥60","≥65","≥70","≥75","≥80"];
const sum = values => values.reduce((a,b) => a+b,0);
const pct = n => n == null ? "—" : n > 0 && n < .1 ? "<0.1%" : n.toFixed(1)+"%";

function shares(counts) {
    if (!counts || !sum(counts)) return null;
    return counts.map(x => 100*x/sum(counts));
}

export function sleepBands(days, baseline, select) {
    const card = el("section","card sleep-bands");
    const ref = shares(baseline?.counts);
    const data = days.map(d => shares(d.sleep_band_counts));
    const latest = data.findLastIndex(Boolean);
    const head = el("div","quarter-heading");
    const subtitle = ref ? `未跑步基准 · ${baseline.start} 至 ${baseline.end} · ${baseline.nights} 晚` : "暂无历史分布基准";
    add(head,el("h2","","睡眠心率分布"),el("p","quarter-note",subtitle));
    const plot = el("div","band-plot");
    const summary = el("div","band-summary");
    const mode = el("select");
    mode.setAttribute("aria-label","心率占比范围");
    modes.forEach(label => mode.add(new Option(label)));
    const recent = el("button","","最新有效夜");
    recent.type = "button";
    recent.disabled = latest < 0;
    recent.addEventListener("click",()=>select(latest));
    const chart = add(el("div","band-chart"),add(el("div","quarter-heading"),mode,recent),summary,plot,
        el("p","quarter-note","按醒来日排列 · 点击柱形联动查看 · 斜纹为缺测"));
    const detail = el("div","band-detail");
    add(card,head,add(el("div","band-body"),chart,detail));
    let current, start = Math.max(0,days.length-14);
    function inspect(index) {
        current = index;
        if (index < start || index >= start+14) start = Math.max(0,Math.min(index-6,days.length-14));
        const end = Math.min(days.length,start+14);
        const m = mode.selectedIndex;
        const focus = values => !values ? null : sum(m===1 ? values.slice(0,2) : values.slice(m ? m+1 : 4));
        const value = focus(data[index]), base = focus(ref);
        const limit = m ? Math.min(100,Math.max(1,...data.map(focus).filter(Number.isFinite),base||0)) : 100;
        const top = [1,2,5,10,20,40,60,80,100].find(x=>x>=limit);
        summary.replaceChildren(el("span","",modes[m||3]+" 次/分"),el("strong","",pct(value)),
            el("span","",ref ? "基准 "+pct(base) : "无基准"));
        const grid = el("div","band-grid");
        plot.replaceChildren(grid);
        for (const tick of [0,0.5,1]) {
            const line = el("div","band-tick",top*tick+"%");
            line.style.bottom = tick*100+"%";
            grid.append(line);
        }
        if (m && ref) {
            const line = el("div","band-reference");
            line.style.bottom = 100*base/top+"%";
            grid.append(line);
        }
        for(let i=start;i<end;i++) {
            const values = data[i];
            const bar = el("button","band-bar"+(values ? "" : " missing"));
            bar.type = "button";
            bar.setAttribute("aria-label",days[i].date+" "+modes[m||3]+" "+pct(focus(values)));
            if (i===index) bar.setAttribute("aria-current","date");
            bar.onclick = ()=>select(i);
            if (values) (m ? [focus(values)] : values).forEach((v,j)=>{
                const segment = el("i");
                segment.style.height = v*100/top+"%";
                segment.style.background = m ? (m===1 ? colors[1] : "#15867e") : colors[j];
                bar.append(segment);
            });
            if (i===start || i===end-1 || (end-start>=7 && i===start+6))
                bar.append(el("span","",days[i].date.slice(5)));
            grid.append(bar);
        }
        const counts = days[index].sleep_band_counts;
        const meta = counts ? sum(counts)+" 个有效点" : "当晚数据不足";
        detail.replaceChildren(add(el("div","quarter-heading"),el("b","",days[index].date),el("small","",meta)));
        function row(...cells) {
            detail.append(add(el("div","band-row"),...cells));
        }
        row(...["次/分","当晚","基准","差值¹"].map(x=>el("span","",x)));
        labels.forEach((label,j)=>{
            const key = el("span","",label);
            key.style.setProperty("--swatch",colors[j]);
            const v = data[index]?.[j], b = ref?.[j];
            const diff = v==null || b==null ? null : Number((v-b).toFixed(1));
            row(key,el("b","",pct(v)),el("span","",pct(b)),el("span","",diff==null ? "—" : (diff>0?"+":"")+diff.toFixed(1)));
        });
        detail.append(el("p","quarter-note","¹ 当晚减基准，单位为百分点。"+(m && ref ? "虚线为基准占比。" : "")));
    }
    mode.onchange = ()=>inspect(current);
    return {card,inspect};
}
