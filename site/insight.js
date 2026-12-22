const $ = id => document.getElementById(id);
const preference = "deerflow-registry.locale";
let locale = navigator.language?.startsWith("zh") ? "zh-CN" : "en-US";
try {
  const saved = localStorage.getItem(preference);
  if (saved === "zh-CN" || saved === "en-US") locale = saved;
} catch { /* storage may be disabled */ }

const copy = {
  marketplace: ["DeerFlow Marketplace", "DeerFlow 扩展市场"],
  catalog: ["Catalog", "扩展目录"],
  repository: ["GitHub repository", "GitHub 仓库"],
  title: ["Extension insights", "扩展下载趋势"],
  intro: ["Follow published extension downloads over time, from the ecosystem to an individual package.", "了解已发布扩展的下载趋势，从整个生态深入到每一个扩展。"],
  coverage: ["Packages with data", "有下载数据的扩展"],
  history: ["Downloads · available history", "历史下载量（统计窗口）"],
  week: ["Last 7 days", "近7天"],
  month: ["Last 30 days", "近30天"],
  trend: ["Ecosystem trend", "生态下载趋势"],
  historyRange: ["Available history", "全部可用历史"],
  daily: ["Daily", "每日"],
  cumulative: ["Cumulative", "累计"],
  ranking: ["Package downloads", "扩展下载排行"],
  search: ["Search packages", "搜索扩展"],
  sort: ["Sort by", "排序方式"],
  name: ["Package name", "扩展包"],
  total: ["Total", "合计"],
  seven: ["7 days", "7天"],
  thirty: ["30 days", "30天"],
  date: ["Date (UTC)", "日期（UTC）"],
  method: ["About these statistics", "统计说明"],
  methodCopy: ["The rolling history covers up to 180 completed UTC days, not lifetime downloads. Counts exclude known mirrors but include CI, automated tests and repeated installations. They do not represent unique users. Missing download rows within the observed window count as zero; unavailable package responses do not. Partial totals omit unavailable packages.", "滚动统计最多涵盖180个完整UTC日，并非历史总下载量。数据排除已知镜像，但含CI、自动化测试和重复安装，不代表唯一用户。观测窗口内缺少的逐日记录记作0；查询失败不计为0，部分合计排除不可用的扩展。"],
  scope: ["Coverage includes catalogued PyPI extensions and a small, explicitly curated list of verified releases awaiting registration. It excludes Skill packs and MCP servers. Data is refreshed by the marketplace's scheduled Pages deployment.", "覆盖已收录的PyPI扩展和少量已核实、等待收录的发布包，不含技能包与MCP服务器。数据随市场的定时Pages部署更新。"],
  json: ["Download snapshot (JSON)", "数据快照（JSON）"],
};
const t = (en, zh) => locale === "zh-CN" ? zh : en;
const fmt = n => n.toLocaleString(locale);
const sum = numbers => numbers.reduce((total, n) => total + n, 0);
const dayNumber = d => Date.parse(d + "T00:00:00Z");
const dayString = n => new Date(n).toISOString().slice(0, 10);
const DAY = 86400000;
const isDate = d => typeof d === "string" && /^\d{4}-\d{2}-\d{2}$/.test(d) && Number.isFinite(dayNumber(d)) && dayString(dayNumber(d)) === d;
let snapshot, packages = [], dates = [], selected, range = 180, mode = "daily", state = "loading";
const available = p => p.status === "available";
const value = (p, d) => p.daily?.[d] ?? 0;
const full = p => dates.map(d => p ? value(p, d) : sum(packages.filter(available).map(item => value(item, d))));

function prepare(data) {
  if (data?.schema_version !== 1 || !Array.isArray(data.packages) || !isDate(data.window_start)) throw new Error("Invalid insight data");
  const seen = new Set();
  for (const p of data.packages) {
    if (!/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(p.package) || seen.has(p.package)) throw new Error("Invalid package");
    seen.add(p.package);
    if (available(p) && (!p.daily || !Object.entries(p.daily).every(([d,n]) => isDate(d) && Number.isSafeInteger(n) && n >= 0))) throw new Error("Invalid series");
  }
  snapshot = data;
  if (isDate(data.as_of)) {
    const allDays = data.packages.filter(available).flatMap(p => Object.keys(p.daily));
    if (allDays.length) {
      const start = Math.max(dayNumber(data.window_start), Math.min(...allDays.map(dayNumber)));
      const end = dayNumber(data.as_of);
      const n = Math.floor((end-start)/DAY)+1;
      if (n < 1 || n > 180) throw new Error("Invalid time window");
      dates = Array.from({length:n}, (_,i) => dayString(start+i*DAY));
    }
  }
  packages = data.packages.map(p => {
    const values = dates.map(d => value(p,d));
    return {...p, total: available(p) ? sum(values) : null, week: available(p) ? sum(values.slice(-7)) : null, month: available(p) ? sum(values.slice(-30)) : null};
  });
  selected = [...packages].sort(compare("total"))[0]?.package;
}

function compare(key) {
  return (a,b) => key === "name" ? a.package.localeCompare(b.package)
    : (b[key] ?? -1) - (a[key] ?? -1) || a.package.localeCompare(b.package);
}

const svgNS = "http://www.w3.org/2000/svg";
function svgNode(tag, attrs, label) {
  const n = document.createElementNS(svgNS,tag);
  for (const [k,v] of Object.entries(attrs)) n.setAttribute(k,v);
  if (label !== undefined) n.textContent = label;
  return n;
}
function node(tag, text, className) {
  const n = document.createElement(tag);
  if (text !== undefined) n.textContent = text;
  if (className) n.className = className;
  return n;
}

function chart(svg, readout, p, compact=false) {
  svg.replaceChildren();
  const W=compact?450:900, H=compact?230:280, left=55, right=18, top=16, bottom=33;
  svg.setAttribute("viewBox", "0 0 "+W+" "+H);
  if (!dates.length || (p && !available(p)) || (!p && !packages.some(available))) {
    readout.textContent=t("No download data available.", "暂时没有可用下载数据。");
    return;
  }
  let vals=full(p), acc=0;
  if (mode === "cumulative") vals=vals.map(n => acc+=n);
  const ds=dates.slice(-range);
  vals=vals.slice(-range);
  const plotW=W-left-right, plotH=H-top-bottom;
  const scale=Math.max(4, Math.ceil(Math.max(...vals)/4)*4);
  const x=i=>left+(i+.5)*plotW/ds.length, y=n=>top+plotH-n/scale*plotH;
  for (let i=0;i<=4;i++) {
    const n=scale*i/4, yy=y(n);
    svg.append(svgNode("line",{x1:left,x2:W-right,y1:yy,y2:yy,class:"tick"}));
    svg.append(svgNode("text",{x:left-6,y:yy+4,"text-anchor":"end"},fmt(n)));
  }
  const pts=vals.map((n,i)=>x(i)+","+y(n));
  if (vals.length>1) {
    svg.append(svgNode("path",{d:"M"+x(0)+","+y(0)+" L"+pts.join(" L")+" L"+x(vals.length-1)+","+y(0)+" Z",class:"area"}));
    svg.append(svgNode("polyline",{points:pts.join(" "),class:"curve"}));
  }
  const stride=Math.max(1,Math.ceil(ds.length/(compact?5:8)));
  function show(i) { readout.textContent=ds[i]+" UTC · "+(mode==="daily"?t("Daily", "当日"):t("Cumulative", "累计"))+" "+fmt(vals[i]); }
  // One focusable sample per visible date, with a larger point at small ranges.
  vals.forEach((n,i)=>{
    const sample=svgNode("circle",{cx:x(i),cy:y(n),r:ds.length>60?1.8:3.8,class:"sample",tabindex:0,"aria-label":ds[i]+" "+fmt(n)});
    sample.append(svgNode("title",{},ds[i]+": "+fmt(n)));
    for (const event of ["focus","pointerenter","click"]) sample.addEventListener(event,()=>show(i));
    svg.append(sample);
    if(i===0||i===ds.length-1||(i%stride===0 && i<ds.length-1-stride/2))
      svg.append(svgNode("text",{x:x(i),y:H-9,"text-anchor":"middle"},ds[i].slice(5)));
  });
  show(vals.length-1);
}

function buttons() {
  document.querySelectorAll("[data-range]").forEach(b=>b.setAttribute("aria-pressed", String(Number(b.dataset.range)===range)));
  document.querySelectorAll("[data-mode]").forEach(b=>b.setAttribute("aria-pressed", String(b.dataset.mode===mode)));
}
function renderSummary() {
  const covered=packages.filter(available);
  const series=full(null);
  $("coverage").textContent=covered.length+" / "+packages.length;
  $("total").textContent=covered.length?fmt(sum(series)):"—";
  $("week").textContent=covered.length?fmt(sum(series.slice(-7))):"—";
  $("month").textContent=covered.length?fmt(sum(series.slice(-30))):"—";
  $("historyDates").textContent=dates.length?dates[0]+" – "+dates.at(-1):"";
  const missing=packages.length-covered.length;
  $("status").textContent=(snapshot.as_of?t("Latest observed day: ", "最新观测日：")+snapshot.as_of+" UTC":t("No observations yet.", "暂时没有观测数据。"))+
    (missing?(" · "+t("Partial coverage: ", "部分数据缺失：")+missing+t(" packages unavailable or without data", " 个扩展无数据或查询失败")):"")+
    " · "+t("Snapshot generated: ", "快照生成：")+snapshot.generated_at.slice(0,10)+" UTC";
  chart($("overviewChart"),$("overviewReadout"),null);
  if(series.length) {
    const peak=Math.max(...series);
    $("peak").textContent=t("Peak daily downloads: ", "单日下载峰值：")+fmt(peak)+" · "+dates[series.indexOf(peak)]+" UTC";
  } else $("peak").textContent="";
}
function renderRanking() {
  const query=$("search").value.trim().toLowerCase();
  const rows=[...packages].sort(compare($("sort").value)).filter(p=>p.package.includes(query));
  const max=Math.max(1,...packages.map(p=>p.total??0));
  $("ranking").replaceChildren(...rows.map(p=>{
    const tr=node("tr");
    if(p.package===selected)tr.className="selected";
    const td=node("td"), button=node("button",p.package.replace(/^deerflow-extension-/,""));
    button.type="button";
    button.setAttribute("aria-pressed",String(p.package===selected));
    button.addEventListener("click",()=>{selected=p.package;renderRanking();renderDetail();if(window.innerWidth<=800)$("packageDetail").scrollIntoView({block:"start"});});
    td.append(button,node("small",p.listed?t("Catalogued", "已收录"):t("Awaiting listing", "待收录")));
    if(!available(p))td.append(node("small",p.status==="no_data"?t("No download records","暂无下载记录"):t("Unavailable","查询失败")));
    tr.append(td);
    for(const key of ["total","week","month"]){
      const cell=node("td",p[key]===null?"—":fmt(p[key]));
      if(key==="total"&&p.total!==null){const bar=node("div",undefined,"insight-bar"), fill=node("span");fill.style.width=(100*p.total/max)+"%";bar.append(fill);cell.append(bar);}
      tr.append(cell);
    }
    return tr;
  }));
  $("matches").textContent=t("Showing ", "显示 ")+rows.length+" / "+packages.length+t(" packages", " 个扩展");
}
function renderDetail() {
  const p=packages.find(p=>p.package===selected);
  $("packageTitle").textContent=p?.package??t("Select a package", "选择扩展");
  $("packageData").hidden=!p||!available(p);
  $("pypiLink").hidden=$("statsLink").hidden=!p;
  if(!p){$("packageStatus").textContent="";return;}
  const encoded=encodeURIComponent(p.package);
  $("pypiLink").href="https://pypi.org/project/"+encoded+"/";
  $("statsLink").href="https://pypistats.org/packages/"+encoded;
  $("packageStatus").textContent=(p.listed?t("Catalogued", "已收录"):t("Awaiting listing", "待收录"))+
    (p.version?" · v"+p.version:"")+" · "+(available(p)?t("Download records available", "下载记录可用"):p.status==="no_data"?t("No download records", "暂无下载记录"):t("Statistics unavailable", "统计查询失败"));
  if(!available(p))return;
  for(const [id,key] of [["packageTotal","total"],["packageWeek","week"],["packageMonth","month"]])$(""+id).textContent=fmt(p[key]);
  chart($("packageChart"),$("packageReadout"),p,true);
  let cumulative=0;
  const days=dates.map(d=>[d,value(p,d),cumulative+=value(p,d)]).slice(-range).reverse();
  $("packageDays").replaceChildren(...days.map(([d,n,c])=>{const row=node("tr");row.append(node("td",d),node("td",fmt(n)),node("td",fmt(c)));return row;}));
}
function applyLanguage() {
  document.documentElement.lang=locale;
  document.title=t("DeerFlow Marketplace Insights","DeerFlow 扩展下载趋势");
  document.querySelectorAll("[data-copy]").forEach(n=>{n.textContent=copy[n.dataset.copy][locale==="zh-CN"?1:0];});
  $("search").placeholder=t("Search packages","搜索扩展");
  document.querySelectorAll("[data-locale]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.locale===locale)));
  document.querySelector(".languages").setAttribute("aria-label",t("Language","语言"));
  if(state==="ready"){renderSummary();renderRanking();renderDetail();}
  else $("status").textContent=state==="loading"?t("Loading download statistics…","正在加载下载统计…"):t("Download statistics are currently unavailable. The catalog remains accessible.","下载统计暂时不可用，仍可访问扩展目录。");
}
for(const b of document.querySelectorAll("[data-locale]"))b.addEventListener("click",()=>{locale=b.dataset.locale;try{localStorage.setItem(preference,locale);}catch{}applyLanguage();});
for(const b of document.querySelectorAll("[data-range]"))b.addEventListener("click",()=>{range=Number(b.dataset.range);buttons();if(state==="ready"){renderSummary();renderDetail();}});
for(const b of document.querySelectorAll("[data-mode]"))b.addEventListener("click",()=>{mode=b.dataset.mode;buttons();if(state==="ready"){renderSummary();renderDetail();}});
$("search").addEventListener("input",renderRanking);
$("sort").addEventListener("change",renderRanking);
buttons();
applyLanguage();
try {
  const response=await fetch("./download-insights.json");
  if(!response.ok)throw new Error("Missing snapshot");
  prepare(await response.json());
  state="ready";
  $("dashboard").hidden=false;
} catch {
  state="error";
}
applyLanguage();
