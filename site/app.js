const grid = document.querySelector("#entries");
const summary = document.querySelector("#summary");
const query = document.querySelector("#query");
const dialog = document.querySelector("#detail");
const details = document.querySelector("#detail-content");
const filters = document.querySelectorAll("[data-kind]");
const languages = document.querySelectorAll("[data-locale]");
const preference = "deerflow-registry.locale";
let entries = [];
let selectedKind = "all";
let state = "loading";
let locale = navigator.language?.startsWith("zh") ? "zh-CN" : "en-US";
try {
  const saved = localStorage.getItem(preference);
  if (saved === "zh-CN" || saved === "en-US") locale = saved;
} catch {
  // Browser privacy settings can disable storage.
}

function t(en, zh) {
  return locale === "zh-CN" ? zh : en;
}

function kindLabel(kind) {
  return { extension: t("Extension", "扩展"), skill_pack: t("Skill pack", "技能包"), mcp: "MCP" }[kind];
}

function applyLanguage() {
  document.documentElement.lang = locale;
  document.title = t("DeerFlow Marketplace", "DeerFlow 扩展市场");
  document.querySelector(".brand-name").textContent = document.title;
  document.querySelector(".insights-link").textContent = t("Insights", "下载趋势");
  document.querySelector(".repo").textContent = t("GitHub repository ↗", "GitHub 仓库 ↗");
  document.querySelector(".languages").setAttribute("aria-label", t("Language", "语言"));
  for (const button of languages) {
    button.setAttribute("aria-pressed", String(button.dataset.locale === locale));
  }
  const [first, second] = document.querySelectorAll("#page-title span");
  first.textContent = t("Find an extension", "为 DeerFlow");
  second.textContent = t("for DeerFlow.", "寻找扩展");
  document.querySelector(".hero p").textContent = t(
    "Explore extensions, Skill packs and MCP servers for your DeerFlow deployment.",
    "探索适用于 DeerFlow 的扩展、技能包和 MCP 服务器。"
  );
  document.querySelector(".listing").setAttribute("aria-label", t("Catalog", "目录"));
  document.querySelector(".filters").setAttribute("aria-label", t("Filter by type", "按类型筛选"));
  const labels = { all: t("All", "全部"), extension: t("Extensions", "扩展"), skill_pack: t("Skills", "技能包"), mcp: "MCP" };
  for (const button of filters) button.textContent = labels[button.dataset.kind];
  document.querySelector(".search span").textContent = t("Search the catalog", "搜索目录");
  query.placeholder = t("Search extensions, Skills, MCP…", "搜索扩展、技能包、MCP…");
  document.querySelector(".footer a:first-child").textContent = t("Catalog JSON", "目录 JSON");
  document.querySelector(".compat-status").textContent = t("Compatibility report (JSON)", "兼容性报告（JSON）");
  document.querySelector(".footer a:last-child").textContent = t("Submit an entry ↗", "提交收录申请 ↗");
  const close = document.querySelector(".close");
  close.title = t("Close details", "关闭详情");
  close.setAttribute("aria-label", close.title);
  render();
  if (dialog.open) syncDetail();
}

for (const button of languages) {
  button.addEventListener("click", () => {
    locale = button.dataset.locale;
    try {
      localStorage.setItem(preference, locale);
    } catch {
      // Keep the selected language for this page.
    }
    applyLanguage();
  });
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function copyFor(entry) {
  return entry.locales?.[locale] ?? entry.locales?.["en-US"] ?? { title: entry.name, description: entry.summary };
}

function link(label, address) {
  if (!address) return null;
  const url = new URL(address);
  if (url.protocol !== "https:") return null;
  const node = element("a", label);
  node.href = url.href;
  return node;
}

function hostingBadge(entry) {
  const url = new URL(entry.repository_url);
  const owner = url.hostname === "github.com"
    ? url.pathname.match(/^\/([a-zA-Z0-9-]+)\/[^/]+/)?.[1]
    : undefined;
  if (owner?.toLowerCase() === "deer-flow") {
    return t("Hosted by deer-flow", "DeerFlow 组织托管");
  }
  return t("Third-party hosting", "第三方托管") + " · " + (owner ?? url.hostname);
}

function listingBadges(entry) {
  const badges = element("div", "", "badges");
  badges.append(element("span", kindLabel(entry.kind), "chip"));
  badges.append(element("span", hostingBadge(entry), "chip support-chip"));
  if (entry.support.level === "deerflow-community") {
    badges.append(element("span", t("DeerFlow community maintained", "DeerFlow 社区维护"), "chip support-chip"));
  }
  return badges;
}

function compatibilityLabel(compatibility) {
  const hosts = compatibility?.verified_hosts ?? [];
  const stable = hosts.find(host => !host.version.endsWith("-dev"));
  if (stable) return `DeerFlow ${stable.version}`;
  if (hosts.length) return `DeerFlow ${hosts[0].version} · ${t("development snapshot", "开发快照")}`;
  return null;
}

function verifiedIcon() {
  const icon = element("span", "✓", "verified-icon");
  const label = locale === "zh-CN" ? "兼容性已验证" : "Compatibility verified";
  icon.title = label;
  icon.setAttribute("role", "img");
  icon.setAttribute("aria-label", label);
  return icon;
}

function entryURL(entry) {
  const url = new URL(location.href);
  url.searchParams.set("entry", entry.id);
  return url;
}

function render() {
  if (state !== "ready") {
    summary.textContent = state === "loading"
      ? t("Loading the catalog…", "正在加载目录…")
      : t("The catalog is unavailable. Please try again later.", "暂时无法加载目录，请稍后重试。");
    return;
  }
  const words = query.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const matching = entries.filter(entry => {
    const translations = Object.values(entry.locales ?? {}).flatMap(copy => [copy.title, copy.description]);
    const searchable = [entry.id, entry.name, entry.summary, entry.category, ...translations].join(" ").toLowerCase();
    return (selectedKind === "all" || entry.kind === selectedKind) && words.every(term => searchable.includes(term));
  });
  summary.textContent = matching.length
    ? t(`${matching.length} ${matching.length === 1 ? "entry" : "entries"}`, `共 ${matching.length} 项`)
    : t("No matching entries.", "没有匹配的条目。");
  grid.replaceChildren(...matching.map(entry => {
    const button = element("a", "", "card");
    button.href = entryURL(entry).href;
    const copy = copyFor(entry);
    button.append(listingBadges(entry), element("h2", copy.title), element("p", copy.description));
    const release = entry.latest_verified_release;
    if (release) {
      const compatibility = compatibilityLabel(release.compatibility);
      const version = element("span", [`v${release.version}`, compatibility].filter(Boolean).join(" · "), "version");
      if (release.compatibility?.verified_hosts?.length) {
        version.append(verifiedIcon());
      }
      button.append(version);
    }
    button.addEventListener("click", event => {
      if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      history.pushState({}, "", button.href);
      showDetail(entry);
    });
    return button;
  }));
}

function showDetail(entry) {
  const copy = copyFor(entry);
  const heading = element("h2", copy.title);
  heading.id = "detail-title";
  details.replaceChildren(listingBadges(entry), heading, element("p", copy.description));
  for (const owner of entry.support.maintainers ?? []) {
    const name = owner.type === "github-user" ? owner.login : `${owner.organization}/${owner.slug}`;
    details.append(element("p", `${t("Maintainer:", "维护者")} ${name}`));
  }
  if (copy.usage?.length) {
    const list = element("ul");
    for (const step of copy.usage) list.append(element("li", `${step.title} — ${step.description}`));
    details.append(element("h3", t("How to use it", "使用方法")), list);
  }

  const release = entry.latest_verified_release;
  if (release) {
    details.append(element("h3", `${t("Latest verified release", "最新已验证版本")} · ${release.version}`));
    if (release.requires_python) details.append(element("p", `Python ${release.requires_python}`));
    const compatibility = release.compatibility;
    if (compatibility?.requires_deerflow) {
      details.append(element("p", `${t("Declared DeerFlow compatibility:", "声明兼容的 DeerFlow 版本")} ${compatibility.requires_deerflow}`));
    }
    for (const host of compatibility?.verified_hosts ?? []) {
      const paragraph = element("p", `DeerFlow ${host.version}`);
      paragraph.append(verifiedIcon(), document.createTextNode(" · "), link(t("CI result ↗", "CI 结果 ↗"), host.ci_url));
      if (host.version.endsWith("-dev")) {
        paragraph.append(document.createTextNode(locale === "zh-CN" ? " · 仅验证 CI 使用的开发快照" : " · Verified for the development snapshot used by CI"));
        if (host.host_commit) paragraph.append(element("code", " " + host.host_commit.slice(0, 12)));
      }
      details.append(paragraph);
    }
    if (release.requires_extension_api) details.append(element("p", `${t("Extension API", "扩展 API")} ${release.requires_extension_api}`));
    details.append(element("p", t("From the root of your DeerFlow checkout:", "在 DeerFlow 仓库根目录运行")));
    details.append(element("pre", `make extension-install SOURCE="${entry.distribution.package}==${release.version}"`));
  }
  const links = element("div", "", "detail-links");
  const serverId = entry.distribution.server_id;
  const server = serverId ? `https://registry.modelcontextprotocol.io/v0.1/servers/${encodeURIComponent(serverId)}/versions/${encodeURIComponent(entry.distribution.version)}` : null;
  for (const node of [link(t("Documentation ↗", "文档 ↗"), entry.docs_url), link(t("Source ↗", "源码 ↗"), entry.repository_url), link("PyPI ↗", release?.url), link(t("MCP Registry ↗", "MCP 注册表 ↗"), server), link(t("Report an issue ↗", "反馈问题 ↗"), entry.support.issue_url)]) {
    if (node) links.append(node);
  }
  details.append(links);
  if (!dialog.open) dialog.showModal();
}

function syncDetail() {
  const current = new URL(location.href).searchParams.get("entry");
  const entry = entries.find(item => item.id === current);
  if (entry) showDetail(entry);
  else if (dialog.open) dialog.close();
}

dialog.addEventListener("close", () => {
  const url = new URL(location.href);
  url.searchParams.delete("entry");
  history.replaceState({}, "", url);
});
window.addEventListener("popstate", syncDetail);
query.addEventListener("input", render);
for (const button of filters) {
  button.addEventListener("click", () => {
    selectedKind = button.dataset.kind;
    for (const filter of filters) filter.setAttribute("aria-pressed", String(filter === button));
    render();
  });
}

applyLanguage();

try {
  const response = await fetch("./catalog.json");
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const catalog = await response.json();
  entries = catalog.entries.filter(entry => entry.kind !== "extension" || entry.latest_verified_release);
  state = "ready";
  render();
  syncDetail();
} catch (error) {
  state = "error";
  render();
  console.error(error);
}
