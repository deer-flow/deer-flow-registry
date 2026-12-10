const grid = document.querySelector("#entries");
const summary = document.querySelector("#summary");
const query = document.querySelector("#query");
const dialog = document.querySelector("#detail");
const details = document.querySelector("#detail-content");
const filters = document.querySelectorAll("[data-kind]");
const kinds = { extension: "Extension", skill_pack: "Skill pack", mcp: "MCP" };
let entries = [];
let selectedKind = "all";
const locale = navigator.language.startsWith("zh") ? "zh-CN" : "en-US";

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function copyFor(entry) {
  return entry.locales?.[locale] ?? { title: entry.name, description: entry.summary };
}

function link(label, address) {
  if (!address) return null;
  const url = new URL(address);
  if (url.protocol !== "https:") return null;
  const node = element("a", label);
  node.href = url.href;
  return node;
}

function hostedByDeerFlow(entry) {
  const url = new URL(entry.repository_url);
  return url.hostname === "github.com" && url.pathname.startsWith("/deer-flow/");
}

function supportBadge(entry) {
  if (entry.support.level === "deerflow-community") {
    return locale === "zh-CN" ? "DeerFlow 社区维护" : "DeerFlow community maintained";
  }
  if (hostedByDeerFlow(entry)) return locale === "zh-CN" ? "DeerFlow 组织托管" : "Hosted by deer-flow";
  return null;
}

function compatibilityLabel(compatibility) {
  if (compatibility?.requires_deerflow) return `DeerFlow ${compatibility.requires_deerflow}`;
  const first = compatibility?.verified_hosts?.[0];
  if (first) return `DeerFlow ${first.version}`;
  return locale === "zh-CN" ? "DeerFlow 发布版本待验证" : "DeerFlow release compatibility unverified";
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
  const words = query.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const matching = entries.filter(entry => {
    const copy = copyFor(entry);
    const searchable = [entry.id, entry.name, entry.summary, entry.category, copy.title, copy.description].join(" ").toLowerCase();
    return (selectedKind === "all" || entry.kind === selectedKind) && words.every(term => searchable.includes(term));
  });
  summary.textContent = matching.length ? `${matching.length} ${matching.length === 1 ? "entry" : "entries"}` : "No matching entries.";
  grid.replaceChildren(...matching.map(entry => {
    const button = element("a", "", "card");
    button.href = entryURL(entry).href;
    const copy = copyFor(entry);
    const badges = element("div", "", "badges");
    badges.append(element("span", kinds[entry.kind], "chip"));
    const badge = supportBadge(entry);
    if (badge) badges.append(element("span", badge, "chip support-chip"));
    button.append(badges, element("h2", copy.title), element("p", copy.description));
    const release = entry.latest_stable_release;
    if (release) {
      const compatibility = compatibilityLabel(release.compatibility);
      const version = element("span", [`v${release.version}`, compatibility].filter(Boolean).join(" · "), "version");
      if (!release.compatibility?.requires_deerflow && release.compatibility?.verified_hosts?.length) {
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
  const badge = supportBadge(entry);
  details.replaceChildren(element("span", kinds[entry.kind], "chip"), heading, element("p", copy.description));
  const support = entry.support.level === "deerflow-community" ? "DeerFlow community support" : "Community listing";
  details.append(element("p", badge ?? support));
  for (const owner of entry.support.maintainers ?? []) {
    const name = owner.type === "github-user" ? owner.login : `${owner.organization}/${owner.slug}`;
    details.append(element("p", `Maintainer: ${name}`));
  }
  if (copy.usage?.length) {
    const list = element("ul");
    for (const step of copy.usage) list.append(element("li", `${step.title} — ${step.description}`));
    details.append(element("h3", "How to use it"), list);
  }

  const release = entry.latest_stable_release;
  if (release) {
    details.append(element("h3", `Latest stable release · ${release.version}`));
    if (release.requires_python) details.append(element("p", `Python ${release.requires_python}`));
    const compatibility = release.compatibility;
    if (compatibility?.requires_deerflow) {
      details.append(element("p", `Declared DeerFlow compatibility: ${compatibility.requires_deerflow}`));
    }
    for (const host of compatibility?.verified_hosts ?? []) {
      const paragraph = element("p", `DeerFlow ${host.version}`);
      paragraph.append(verifiedIcon(), document.createTextNode(" · "), link("CI result ↗", host.ci_url));
      details.append(paragraph);
    }
    if (!compatibility?.requires_deerflow && !compatibility?.verified_hosts?.length) {
      details.append(element("p", compatibilityLabel(compatibility)));
    }
    if (release.requires_extension_api) details.append(element("p", `Extension API ${release.requires_extension_api}`));
    details.append(element("p", "From the root of your DeerFlow checkout:"));
    details.append(element("pre", `make extension-install SOURCE="${entry.distribution.package}==${release.version}"`));
  }
  const links = element("div", "", "detail-links");
  const serverId = entry.distribution.server_id;
  const server = serverId ? `https://registry.modelcontextprotocol.io/v0.1/servers/${encodeURIComponent(serverId)}/versions/${encodeURIComponent(entry.distribution.version)}` : null;
  for (const node of [link("Documentation ↗", entry.docs_url), link("Source ↗", entry.repository_url), link("PyPI ↗", release?.url), link("MCP Registry ↗", server), link("Report an issue ↗", entry.support.issue_url)]) {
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

try {
  const response = await fetch("./catalog.json");
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const catalog = await response.json();
  entries = catalog.entries;
  render();
  syncDetail();
} catch (error) {
  summary.textContent = "The catalog is unavailable. Please try again later.";
  console.error(error);
}
