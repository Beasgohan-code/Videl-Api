/**
 * Videl-Api Telegram WebApp
 * Vanilla JavaScript, no build step, no external dependencies
 * Works inside Telegram WebApp and as a regular web page
 * Features: Auth, Dashboard, Search, Downloads with progress, Favorites, Settings, Admin
 */

// ---------------------------------------------------------------------------
// Telegram WebApp SDK
// ---------------------------------------------------------------------------

const tg = window.Telegram?.WebApp || null;

function getInitData() {
    return tg?.initData || "";
}

function getTelegramUser() {
    return tg?.initDataUnsafe?.user || null;
}

function isTelegramWebApp() {
    return !!tg;
}

function getThemeParams() {
    return tg?.themeParams || {};
}

function initWebApp() {
    if (!tg) return;
    try {
        tg.ready();
        tg.expand();
        tg.MainButton.setText("Create API Key");
        tg.MainButton.show();
        tg.SecondaryButton.hide();
        tg.BackButton.hide();
        tg.MainButton.off("click");
        tg.MainButton.on("click", () => {
            if (currentView === "dashboard") {
                openCreateKeyModal();
            }
        });
    } catch { }
}

function haptic(type) {
    if (!tg) return;
    try {
        if (type === "success") tg.HapticFeedback.notificationOccurred("success");
        else if (type === "error") tg.HapticFeedback.notificationOccurred("error");
        else if (type === "warning") tg.HapticFeedback.notificationOccurred("warning");
        else tg.HapticFeedback.impactOccurred(type);
    } catch { }
}

function showToast(message, type = "info") {
    const container = document.getElementById("toast-container");
    if (!container) return;
    const toast = document.createElement("div");
    toast.className = `toast toast-${type}`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => {
        toast.style.opacity = "0";
        setTimeout(() => toast.remove(), 300);
    }, 3000);
    haptic(type === "error" ? "error" : "selection");
}

// ---------------------------------------------------------------------------
// API client
// ---------------------------------------------------------------------------

let apiToken = localStorage.getItem("videl_token") || "";

const api = {
    setToken(token) { apiToken = token; },
    get headers() {
        return {
            "Content-Type": "application/json",
            ...(apiToken ? { Authorization: `Bearer ${apiToken}` } : {}),
        };
    },
    async request(path, opts = {}) {
        const res = await fetch(path, {
            ...opts,
            headers: { ...this.headers, ...(opts.headers || {}) },
        });
        let data = null;
        try { data = await res.json(); } catch { data = {}; }
        return { ok: res.ok, status: res.status, data };
    },
    async getStats() { return this.request("/v1/web/stats"); },
    async listKeys() { return this.request("/v1/web/keys/list"); },
    async createKey(payload) { return this.request("/v1/web/keys/create", { method: "POST", body: JSON.stringify(payload) }); },
    async getKey(keyId) { return this.request(`/v1/web/keys/${keyId}`); },
    async revokeKey(keyId) { return this.request(`/v1/web/keys/${keyId}`, { method: "DELETE" }); },
    async rotateKey(keyId) { return this.request(`/v1/web/keys/${keyId}`, { method: "PATCH" }); },
    async ownerKeys() { return this.request("/v1/web/owner/keys"); },
    async telegramAuth(initData) { return this.request("/v1/web/auth/telegram", { method: "POST", body: JSON.stringify({ init_data: initData }) }); },
    async listDownloads() { return this.request("/v1/download/queue"); },
    async cancelDownload(jobId) { return this.request(`/v1/download/cancel/${jobId}`, { method: "POST" }); },
    async getDownloadStatus(jobId) { return this.request(`/v1/download/status/${jobId}`); },
    async searchMedia(query) { return this.request(`/v1/search?q=${encodeURIComponent(query)}`); },
    async getInfo(url) { return this.request(`/v1/info?url=${encodeURIComponent(url)}`); },
    async getSources() { return this.request("/v1/sources"); },
    async health() { return this.request("/health"); },
};

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

let currentUser = null;
let currentView = "auth";
let downloadsPollInterval = null;

const appEl = document.getElementById("app");
if (!appEl) {
    throw new Error("App container not found");
}

// ---------------------------------------------------------------------------
// DOM helpers
// ---------------------------------------------------------------------------

function el(tag, props = {}, children = []) {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(props)) {
        if (k === "className") e.className = v;
        else if (k === "innerHTML") e.innerHTML = v;
        else if (k === "textContent") e.textContent = v;
        else if (k.startsWith("on") && typeof v === "function") {
            e.addEventListener(k.slice(2).toLowerCase(), v);
        } else if (k === "style" && typeof v === "object") {
            Object.assign(e.style, v);
        } else if (k === "children") {
            (v || []).forEach((c) => {
                if (c) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
            });
        } else {
            e.setAttribute(k, v);
        }
    }
    children.forEach((c) => {
        if (c) e.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    });
    return e;
}

function clear(container) {
    container.innerHTML = "";
}

function esc(text) {
    return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function formatBytes(bytes) {
    if (!bytes && bytes !== 0) return "0 B";
    const k = 1024;
    const sizes = ["B", "KB", "MB", "GB", "TB"];
    const i = Math.floor(Math.log(Math.max(bytes, 1)) / Math.log(k));
    return parseFloat((bytes / Math.pow(k, i)).toFixed(2)) + " " + sizes[i];
}

function formatDuration(seconds) {
    if (!seconds) return "--:--";
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    const s = Math.floor(seconds % 60);
    return h > 0 ? `${h}:${m.toString().padStart(2, "0")}:${s.toString().padStart(2, "0")}` : `${m}:${s.toString().padStart(2, "0")}`;
}

// ---------------------------------------------------------------------------
// Theme
// ---------------------------------------------------------------------------

function applyTheme(theme) {
    if (theme === "dark" || (theme === "system" && window.matchMedia?.("(prefers-color-scheme: dark)").matches)) {
        document.documentElement.setAttribute("data-theme", "dark");
    } else {
        document.documentElement.removeAttribute("data-theme");
    }
}

// ---------------------------------------------------------------------------
// Navigation
// ---------------------------------------------------------------------------

function nav(view) {
    currentView = view;
    render();
    if (tg) {
        try {
            tg.MainButton.setText(getMainButtonLabel(view));
        } catch { }
    }
    // Stop downloads polling when leaving downloads view
    if (view !== "downloads" && downloadsPollInterval) {
        clearInterval(downloadsPollInterval);
        downloadsPollInterval = null;
    }
}

function getMainButtonLabel(view) {
    switch (view) {
        case "auth": return "Sign in";
        case "dashboard": return "Create Key";
        case "search": return "Search";
        case "downloads": return "Add Download";
        case "favorites": return "Add";
        case "settings": return "Sync";
        case "admin": return "Refresh";
        default: return "Menu";
    }
}

// ---------------------------------------------------------------------------
// Render
// ---------------------------------------------------------------------------

async function render() {
    clear(appEl);
    applyTheme(localStorage.getItem("videl_theme") || "system");

    // Top navigation bar
    const navBar = el("div", {
        style: {
            position: "fixed",
            top: 0,
            left: 0,
            right: 0,
            height: isTelegramWebApp() ? "76px" : "56px",
            background: getComputedStyle(document.documentElement).getPropertyValue("--bg-header") || "#fff",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            padding: isTelegramWebApp() ? "8px 16px" : "12px 20px",
            zIndex: "100",
            boxShadow: "0 2px 8px rgba(0,0,0,0.06)",
        },
        children: [
            el("div", {
                style: {
                    display: "flex",
                    alignItems: "center",
                    gap: "8px",
                    fontSize: "1.2rem",
                    fontWeight: "800",
                    color: getComputedStyle(document.documentElement).getPropertyValue("--text-primary") || "#1a1a2e",
                },
                children: [
                    el("span", { textContent: "V" }),
                    el("span", { textContent: "idel-Api" }),
                ],
                onClick: () => nav("dashboard"),
            }),
            el("div", {
                style: {
                    display: "flex",
                    alignItems: "center",
                    gap: "12px",
                },
                children: [
                    currentUser ? el("span", {
                        style: { fontSize: "0.9rem", color: "#666" },
                        textContent: currentUser.first_name || currentUser.username || "User",
                    }) : null,
                    currentUser ? el("button", {
                        style: {
                            background: "#f8f9fa",
                            border: "1px solid #eaeaea",
                            color: "#d63031",
                            borderRadius: "10px",
                            padding: "6px 14px",
                            fontSize: "0.85rem",
                            cursor: "pointer",
                        },
                        textContent: "Sign out",
                        onClick: () => {
                            apiToken = "";
                            localStorage.removeItem("videl_token");
                            api.setToken(null);
                            currentUser = null;
                            nav("auth");
                        },
                    }) : null,
                ],
            }),
        ],
    });

    // Content area
    const content = el("div", {
        style: {
            paddingTop: isTelegramWebApp() ? "92px" : "72px",
            padding: "16px",
            minHeight: "100vh",
            boxSizing: "border-box",
        },
    });

    appEl.appendChild(navBar);
    appEl.appendChild(content);

    // Render view
    switch (currentView) {
        case "auth":
            renderAuthScreen(content);
            break;
        case "dashboard":
            if (!currentUser) {
                content.appendChild(renderEmptyState("🔐", "Please sign in", "Sign in with Telegram to access your dashboard", {
                    text: "Sign in",
                    onClick: () => nav("auth"),
                }));
            } else {
                await renderDashboard(content, currentUser);
            }
            break;
        case "search":
            if (!currentUser) {
                content.appendChild(renderEmptyState("🔐", "Please sign in", "Sign in with Telegram to use search", {
                    text: "Sign in",
                    onClick: () => nav("auth"),
                }));
            } else {
                await renderSearch(content);
            }
            break;
        case "downloads":
            if (!currentUser) {
                content.appendChild(renderEmptyState("🔐", "Please sign in", "Sign in with Telegram to manage downloads", {
                    text: "Sign in",
                    onClick: () => nav("auth"),
                }));
            } else {
                await renderDownloads(content);
                startDownloadsPolling();
            }
            break;
        case "favorites":
            if (!currentUser) {
                content.appendChild(renderEmptyState("🔐", "Please sign in", "Sign in with Telegram to view favorites", {
                    text: "Sign in",
                    onClick: () => nav("auth"),
                }));
            } else {
                await renderFavorites(content);
            }
            break;
        case "settings":
            if (!currentUser) {
                content.appendChild(renderEmptyState("🔐", "Please sign in", "Sign in with Telegram to access settings", {
                    text: "Sign in",
                    onClick: () => nav("auth"),
                }));
            } else {
                await renderSettings(content);
            }
            break;
        case "admin":
            if (!currentUser) {
                content.appendChild(renderEmptyState("🔐", "Please sign in", "Owner access required", {
                    text: "Sign in",
                    onClick: () => nav("auth"),
                }));
            } else {
                await renderAdmin(content);
            }
            break;
    }
}

// ---------------------------------------------------------------------------
// UI components
// ---------------------------------------------------------------------------

function renderEmptyState(icon, title, subtitle, action) {
    return el("div", {
        style: {
            maxWidth: "420px",
            margin: "60px auto",
            padding: "40px",
            textAlign: "center",
        },
        children: [
            el("div", {
                style: {
                    fontSize: "48px",
                    marginBottom: "20px",
                },
                textContent: icon,
            }),
            el("h2", { style: { marginBottom: "8px" }, textContent: title }),
            el("p", { style: { color: "#666", marginBottom: "24px" }, textContent: subtitle }),
            action ? el("button", {
                style: {
                    background: "linear-gradient(135deg, #0088cc, #005588)",
                    color: "#fff",
                    border: "none",
                    padding: "12px 24px",
                    borderRadius: "12px",
                    fontSize: "1rem",
                    fontWeight: "700",
                    cursor: "pointer",
                },
                textContent: action.text,
                onClick: action.onClick,
            }) : null,
        ],
    });
}

function renderPageHeader(title, subtitle) {
    return el("div", {
        style: { marginBottom: "20px" },
        children: [
            el("h2", { style: { margin: 0, fontSize: "1.3rem", fontWeight: "800" }, textContent: title }),
            subtitle ? el("p", { style: { margin: "4px 0 0", color: "#666", fontSize: "0.95rem" }, textContent: subtitle }) : null,
        ],
    });
}

function renderCard(children, style) {
    return el("div", {
        style: {
            background: "#fff",
            borderRadius: "16px",
            padding: "20px",
            boxShadow: "0 4px 20px rgba(0,0,0,0.06)",
            ...(style || {}),
        },
        children,
    });
}

function renderStatCard(label, value, color, icon) {
    return el("div", {
        style: {
            background: "#fff",
            borderRadius: "16px",
            padding: "16px",
            boxShadow: "0 4px 20px rgba(0,0,0,0.06)",
            textAlign: "center",
        },
        children: [
            el("div", { style: { fontSize: "2rem", marginBottom: "8px" }, textContent: icon }),
            el("div", { style: { fontSize: "1.5rem", fontWeight: "800", color: color }, textContent: value }),
            el("div", { style: { fontSize: "0.85rem", color: "#666", marginTop: "4px" }, textContent: label }),
        ],
    });
}

function renderButton(text, onClick, style = {}) {
    return el("button", {
        style: {
            background: "linear-gradient(135deg, #0088cc, #005588)",
            color: "#fff",
            border: "none",
            padding: "12px 20px",
            borderRadius: "12px",
            fontSize: "0.95rem",
            fontWeight: "700",
            cursor: "pointer",
            width: "100%",
            ...style,
        },
        textContent: text,
        onClick,
    });
}

function renderProgressBar(value = 0, status = "queued") {
    const colorMap = {
        queued: "#999",
        downloading: "#0088cc",
        completed: "#00b894",
        failed: "#d63031",
        cancelled: "#666",
        paused: "#fdcb6e",
    };
    return el("div", {
        style: {
            width: "100%",
            height: "8px",
            background: "#eaeaea",
            borderRadius: "4px",
            overflow: "hidden",
            marginTop: "6px",
        },
        children: [
            el("div", {
                style: {
                    width: `${Math.max(0, Math.min(100, value))}%`,
                    height: "100%",
                    background: colorMap[status] || "#999",
                    borderRadius: "4px",
                    transition: "width 0.3s ease",
                },
            }),
        ],
    });
}

// ---------------------------------------------------------------------------
// Auth screen
// ---------------------------------------------------------------------------

function renderAuthScreen(container) {
    clear(container);
    const tgUser = getTelegramUser();
    if (tgUser && isTelegramWebApp()) {
        currentUser = tgUser;
        nav("dashboard");
        return;
    }

    container.appendChild(el("div", {
        className: "auth-card",
        style: {
            maxWidth: "420px",
            margin: "60px auto",
            padding: "40px",
            background: "#fff",
            borderRadius: "20px",
            boxShadow: "0 20px 60px rgba(0,0,0,0.12)",
            textAlign: "center",
        },
        children: [
            el("div", {
                style: {
                    width: "64px",
                    height: "64px",
                    background: "linear-gradient(135deg, #0088cc, #005588)",
                    borderRadius: "16px",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    margin: "0 auto 24px",
                    color: "#fff",
                    fontSize: "28px",
                },
                textContent: "V",
            }),
            el("h2", { style: { marginBottom: "8px" }, textContent: "Videl-Api" }),
            el("p", { style: { color: "#666", marginBottom: "32px", fontSize: "1.1rem" }, textContent: "Sign in with Telegram to create and manage your API keys" }),
            isTelegramWebApp() ? el("button", {
                style: {
                    background: "linear-gradient(135deg, #0088cc, #005588)",
                    color: "#fff",
                    border: "none",
                    padding: "14px 24px",
                    borderRadius: "12px",
                    fontSize: "1rem",
                    fontWeight: "700",
                    cursor: "pointer",
                    width: "100%",
                },
                textContent: "🔐 Sign in with Telegram",
                onClick: () => {
                    tg?.sendData("auth");
                },
            }) : el("p", { style: { color: "#999", fontSize: "0.9rem" }, textContent: "Please open this in Telegram" }),
            el("p", { style: { color: "#999", fontSize: "0.9rem", marginTop: "20px" }, textContent: "Or open this link in Telegram: /getapi" }),
        ],
    }));
}

// ---------------------------------------------------------------------------
// Dashboard
// ---------------------------------------------------------------------------

async function renderDashboard(container, user) {
    clear(container);
    container.appendChild(renderPageHeader("Dashboard", `Welcome back, ${esc(user.first_name || user.username || "User")}`));

    // Stats row
    const statsRow = el("div", {
        style: { display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: "12px", marginBottom: "24px" },
    });

    try {
        const statsRes = await api.getStats();
        const keysRes = await api.listKeys();
        const stats = statsRes.ok ? statsRes.data : {};
        const keys = keysRes.ok ? keysRes.data : [];
        const tierColorMap = { free: "#666", pro: "#0088cc", owner: "#d63031" };
        const userTier = user.tier || "free";
        statsRow.appendChild(renderStatCard("Tier", String(userTier).charAt(0).toUpperCase() + String(userTier).slice(1), tierColorMap[userTier] || "#666", user.tier === "owner" ? "👑" : user.tier === "pro" ? "💎" : "🆓"));
        statsRow.appendChild(renderStatCard("API Keys", keys.length || 0, "#0088cc", "🔑"));
        statsRow.appendChild(renderStatCard("Requests Today", stats.requests_today || 0, "#00b894", "🔍"));
        statsRow.appendChild(renderStatCard("Downloads", stats.downloads_today || 0, "#fdcb6e", "⬇️"));
    } catch {
        statsRow.appendChild(renderStatCard("Tier", "Free", "#666", "🆓"));
        statsRow.appendChild(renderStatCard("API Keys", "0", "#0088cc", "🔑"));
        statsRow.appendChild(renderStatCard("Requests Today", "0", "#00b894", "🔍"));
        statsRow.appendChild(renderStatCard("Downloads", "0", "#fdcb6e", "⬇️"));
    }
    container.appendChild(statsRow);

    // Quick actions grid
    const actionsRow = el("div", {
        style: { display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(160px, 1fr))", gap: "12px", marginBottom: "24px" },
    });

    const actions = [
        { title: "Create Key", icon: "🔑", color: "#0088cc", action: openCreateKeyModal },
        { title: "Search", icon: "🔍", color: "#00b894", action: () => nav("search") },
        { title: "Downloads", icon: "⬇️", color: "#fdcb6e", action: () => nav("downloads") },
        { title: "Favorites", icon: "⭐", color: "#fdcb6e", action: () => nav("favorites") },
        { title: "Settings", icon: "⚙️", color: "#6c5ce7", action: () => nav("settings") },
        { title: "Sources", icon: "📡", color: "#8e44ad", action: async () => {
            try {
                const res = await api.getSources();
                const sources = res.ok ? res.data : [];
                const names = sources.map(s => s.name).join(", ");
                showToast(`Sources: ${names}`, "info");
            } catch { showToast("Failed to load sources", "error"); }
        }},
    ];

    actions.forEach((a) => {
        actionsRow.appendChild(el("button", {
            style: {
                background: "#fff",
                border: "1px solid #eaeaea",
                borderRadius: "16px",
                padding: "18px 12px",
                cursor: "pointer",
                display: "flex",
                flexDirection: "column",
                alignItems: "center",
                gap: "8px",
            },
            children: [
                el("div", { style: { fontSize: "2rem" }, textContent: a.icon }),
                el("div", { style: { fontWeight: "700", fontSize: "0.9rem" }, textContent: a.title }),
            ],
            onClick: a.action,
        }));
    });
    container.appendChild(actionsRow);

    // Recent keys
    const keysSection = el("div", {
        style: { marginTop: "32px" },
        children: [
            el("div", {
                style: { display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "16px" },
                children: [
                    el("h3", { style: { margin: 0, fontSize: "1.1rem", fontWeight: "800" }, textContent: "Recent API Keys" }),
                    el("button", {
                        style: {
                            background: "linear-gradient(135deg, #0088cc, #005588)",
                            color: "#fff",
                            border: "none",
                            padding: "10px 20px",
                            borderRadius: "12px",
                            fontWeight: "700",
                            cursor: "pointer",
                        },
                        textContent: "Create Key",
                        onClick: openCreateKeyModal,
                    }),
                ],
            }),
            el("div", { id: "keys-list", style: { display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(300px, 1fr))", gap: "12px" } }),
        ],
    });
    container.appendChild(keysSection);

    const keysList = document.getElementById("keys-list");
    try {
        const res = await api.listKeys();
        const keyList = res.ok ? res.data : [];
        if (keyList.length === 0) {
            keysList.appendChild(renderEmptyState("🔑", "No API keys yet", "Create your first key to access the API", {
                text: "Create Key",
                onClick: openCreateKeyModal,
            }));
        } else {
            keysList.innerHTML = "";
            keyList.slice(0, 5).forEach((k) => {
                keysList.appendChild(renderKeyCard(k));
            });
        }
    } catch {
        keysList.appendChild(renderEmptyState("⚠️", "Failed to load keys", "Unable to load your API keys"));
    }
}

// ---------------------------------------------------------------------------
// Key card
// ---------------------------------------------------------------------------

function renderKeyCard(k) {
    const tier = k.tier || "free";
    const active = k.active !== false;
    return el("div", {
        style: {
            background: "#fff",
            border: `1px solid ${active ? "#eaeaea" : "#d6303130"}`,
            borderRadius: "12px",
            padding: "16px",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
        },
        children: [
            el("div", {
                style: { flex: 1 },
                children: [
                    el("div", { style: { fontSize: "0.85rem", color: "#999", marginBottom: "4px" }, textContent: "API Key" }),
                    el("div", { style: { fontFamily: "monospace", fontSize: "0.9rem", wordBreak: "break-all", color: "#1a1a2e" }, textContent: String(k.key || k.key_id || "").slice(0, 20) + "..." }),
                    el("div", { style: { fontSize: "0.8rem", color: "#666", marginTop: "6px" }, textContent: `Tier: ${esc(tier)}` }),
                ],
            }),
            el("div", {
                style: { display: "flex", gap: "8px" },
                children: [
                    el("button", {
                        style: { background: "#f8f9fa", border: "1px solid #eaeaea", color: "#d63031", borderRadius: "8px", padding: "6px 12px", fontSize: "0.85rem", cursor: "pointer" },
                        textContent: "Revoke",
                        onClick: () => { api.revokeKey(k.key_id || k.key).then(() => { showToast("Key revoked", "success"); render(); }); },
                    }),
                    el("button", {
                        style: { background: "#f8f9fa", border: "1px solid #eaeaea", color: "#0088cc", borderRadius: "8px", padding: "6px 12px", fontSize: "0.85rem", cursor: "pointer" },
                        textContent: "Rotate",
                        onClick: () => { api.rotateKey(k.key_id || k.key).then(() => { showToast("Key rotated", "success"); render(); }); },
                    }),
                ],
            }),
        ],
    });
}

// ---------------------------------------------------------------------------
// Create key modal
// ---------------------------------------------------------------------------

function openCreateKeyModal() {
    const modal = el("div", {
        style: {
            position: "fixed",
            top: 0, left: 0, right: 0, bottom: 0,
            background: "rgba(0,0,0,0.5)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: "1000",
        },
        children: [
            el("div", {
                style: {
                    background: "#fff",
                    borderRadius: "16px",
                    padding: "24px",
                    width: "320px",
                    boxShadow: "0 20px 60px rgba(0,0,0,0.2)",
                },
                children: [
                    el("h3", { style: { margin: "0 0 16px", fontSize: "1.1rem", fontWeight: "800" }, textContent: "Create API Key" }),
                    el("div", {
                        style: { marginBottom: "16px" },
                        children: [
                            el("label", { style: { display: "block", fontSize: "0.9rem", color: "#666", marginBottom: "6px" }, textContent: "Tier" }),
                            el("select", {
                                id: "create-key-tier",
                                style: { width: "100%", padding: "8px", border: "1px solid #eaeaea", borderRadius: "8px", fontSize: "0.9rem" },
                                children: [
                                    el("option", { value: "free", textContent: "Free" }),
                                    el("option", { value: "pro", textContent: "Pro" }),
                                    el("option", { value: "owner", textContent: "Owner" }),
                                ],
                            }),
                        ],
                    }),
                    el("div", {
                        style: { marginBottom: "20px" },
                        children: [
                            el("label", { style: { display: "block", fontSize: "0.9rem", color: "#666", marginBottom: "6px" }, textContent: "Label (optional)" }),
                            el("input", {
                                id: "create-key-label",
                                type: "text",
                                placeholder: "My API Key",
                                style: { width: "100%", padding: "8px", border: "1px solid #eaeaea", borderRadius: "8px", fontSize: "0.9rem" },
                            }),
                        ],
                    }),
                    el("div", {
                        style: { display: "flex", gap: "8px" },
                        children: [
                            el("button", {
                                style: { background: "#f8f9fa", border: "1px solid #eaeaea", color: "#666", borderRadius: "8px", padding: "10px 20px", fontSize: "0.9rem", cursor: "pointer", flex: 1 },
                                textContent: "Cancel",
                                onClick: () => modal.remove(),
                            }),
                            renderButton("Create", async () => {
                                const tier = document.getElementById("create-key-tier").value;
                                const label = document.getElementById("create-key-label").value || undefined;
                                try {
                                    const res = await api.createKey({ tier, label });
                                    if (res.ok) {
                                        showToast("API key created", "success");
                                        modal.remove();
                                        render();
                                    } else {
                                        showToast(res.data.detail || "Failed to create key", "error");
                                    }
                                } catch {
                                    showToast("Failed to create key", "error");
                                }
                            }),
                        ],
                    }),
                ],
            }),
        ],
    });
    document.body.appendChild(modal);
}

// ---------------------------------------------------------------------------
// Search
// ---------------------------------------------------------------------------

async function renderSearch(container) {
    clear(container);
    container.appendChild(renderPageHeader("Search", "Search media across all sources"));

    const resultsDiv = el("div", { id: "search-results", style: { marginTop: "16px" } });

    container.appendChild(el("div", {
        style: { marginBottom: "16px" },
        children: [
            el("input", {
                id: "search-input",
                type: "text",
                placeholder: "Search for music, videos...",
                style: { width: "100%", padding: "12px", border: "1px solid #eaeaea", borderRadius: "12px", fontSize: "1rem" },
            }),
            el("button", {
                style: { marginTop: "10px" },
                textContent: "Search",
                onClick: doSearch,
            }),
            resultsDiv,
        ],
    }));

    const input = document.getElementById("search-input");
    input.addEventListener("keypress", (e) => { if (e.key === "Enter") doSearch(); });
}

async function doSearch() {
    const input = document.getElementById("search-input");
    const resultsDiv = document.getElementById("search-results");
    const query = input.value.trim();
    if (!query) return;
    resultsDiv.innerHTML = "";
    try {
        const res = await api.searchMedia(query);
        const results = res.ok ? res.data : [];
        if (results.length === 0) {
            resultsDiv.appendChild(renderEmptyState("🔍", "No results", "Try a different search query"));
        } else {
            results.forEach((r) => {
                resultsDiv.appendChild(renderSearchResult(r));
            });
        }
    } catch {
        resultsDiv.appendChild(renderEmptyState("⚠️", "Search failed", "Unable to search at this time"));
    }
}

function renderSearchResult(r) {
    const url = r.url || r.link || "";
    const title = esc(String(r.title || r.name || "Unknown"));
    const artist = esc(String(r.artist || r.author || ""));
    return el("div", {
        style: {
            background: "#fff",
            border: "1px solid #eaeaea",
            borderRadius: "12px",
            padding: "12px",
            marginBottom: "10px",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
        },
        children: [
            el("div", {
                style: { flex: 1 },
                children: [
                    el("div", { style: { fontWeight: "700", fontSize: "0.95rem" }, textContent: title }),
                    artist ? el("div", { style: { fontSize: "0.85rem", color: "#666" }, textContent: artist }) : null,
                ],
            }),
            el("div", {
                style: { display: "flex", gap: "8px" },
                children: [
                    el("button", {
                        style: { background: "#0088cc", color: "#fff", border: "none", borderRadius: "8px", padding: "8px 16px", fontSize: "0.85rem", cursor: "pointer" },
                        textContent: "Download",
                        onClick: async () => {
                            if (!url) return;
                            try {
                                const res = await api.request("/v1/download/queue", {
                                    method: "POST",
                                    body: JSON.stringify({ url }),
                                });
                                if (res.ok) {
                                    showToast("Download started", "success");
                                    nav("downloads");
                                } else {
                                    showToast(res.data.detail || "Failed to start download", "error");
                                }
                            } catch {
                                showToast("Failed to start download", "error");
                            }
                        },
                    }),
                    url ? el("button", {
                        style: { background: "#f8f9fa", border: "1px solid #eaeaea", color: "#666", borderRadius: "8px", padding: "8px 16px", fontSize: "0.85rem", cursor: "pointer" },
                        textContent: "Info",
                        onClick: async () => {
                            try {
                                const res = await api.getInfo(url);
                                if (res.ok && res.data) {
                                    const d = res.data;
                                    showToast(`${d.title || "Unknown"} - ${d.artist || ""}`, "info");
                                }
                            } catch { showToast("Failed to get info", "error"); }
                        },
                    }) : null,
                ],
            }),
        ],
    });
}

// ---------------------------------------------------------------------------
// Downloads with progress tracking
// ---------------------------------------------------------------------------

async function renderDownloads(container) {
    clear(container);
    container.appendChild(renderPageHeader("Downloads", "Manage your download jobs"));

    const addBtn = el("button", {
        style: {
            background: "linear-gradient(135deg, #0088cc, #005588)",
            color: "#fff",
            border: "none",
            padding: "10px 20px",
            borderRadius: "12px",
            fontWeight: "700",
            cursor: "pointer",
            marginBottom: "16px",
        },
        textContent: "+ Add Download",
        onClick: () => {
            const url = prompt("Enter media URL:");
            if (url) startDownload(url);
        },
    });
    container.appendChild(addBtn);

    const listDiv = el("div", { id: "downloads-list" });
    container.appendChild(listDiv);
    await refreshDownloads(listDiv);
}

function startDownloadsPolling() {
    if (downloadsPollInterval) return;
    downloadsPollInterval = setInterval(async () => {
        if (currentView !== "downloads") return;
        const listDiv = document.getElementById("downloads-list");
        if (listDiv) await refreshDownloads(listDiv);
    }, 5000);
}

async function refreshDownloads(listDiv) {
    try {
        const res = await api.listDownloads();
        const jobs = res.ok ? res.data : [];
        listDiv.innerHTML = "";
        if (jobs.length === 0) {
            listDiv.appendChild(renderEmptyState("⬇️", "No downloads", "Start a download from the dashboard or search", {
                text: "Add Download",
                onClick: () => {
                    const url = prompt("Enter media URL:");
                    if (url) startDownload(url);
                },
            }));
        } else {
            jobs.forEach((job) => {
                listDiv.appendChild(renderDownloadCard(job));
            });
        }
    } catch {
        listDiv.appendChild(renderEmptyState("⚠️", "Failed to load downloads", "Unable to load download jobs"));
    }
}

async function startDownload(url) {
    showToast("Starting download...", "info");
    try {
        const res = await api.request("/v1/download/queue", {
            method: "POST",
            body: JSON.stringify({ url }),
        });
        if (res.ok) {
            showToast("Download started", "success");
            nav("downloads");
        } else {
            showToast(res.data.detail || "Failed to start download", "error");
        }
    } catch {
        showToast("Failed to start download", "error");
    }
}

function renderDownloadCard(job) {
    const status = job.status || "unknown";
    const progress = job.progress || 0;
    const statusColors = {
        queued: "#999",
        downloading: "#0088cc",
        completed: "#00b894",
        failed: "#d63031",
        cancelled: "#666",
        paused: "#fdcb6e",
    };
    const statusIcons = {
        queued: "⏳",
        downloading: "⬇️",
        completed: "✅",
        failed: "❌",
        cancelled: "🚫",
        paused: "⏸️",
    };

    const url = job.url || job.title || "Download";
    const shortUrl = url.length > 40 ? url.slice(0, 37) + "..." : url;

    return el("div", {
        style: {
            background: "#fff",
            border: `1px solid #eaeaea`,
            borderRadius: "12px",
            padding: "16px",
            marginBottom: "12px",
            display: "flex",
            flexDirection: "column",
            gap: "10px",
        },
        children: [
            el("div", {
                style: { display: "flex", justifyContent: "space-between", alignItems: "flex-start" },
                children: [
                    el("div", {
                        style: { flex: 1 },
                        children: [
                            el("div", { style: { fontWeight: "700", fontSize: "0.95rem" }, textContent: esc(shortUrl) }),
                            el("div", {
                                style: { fontSize: "0.85rem", color: "#666", marginTop: "4px" },
                                textContent: `${statusIcons[status] || "❓"} ${esc(String(status).charAt(0).toUpperCase() + String(status).slice(1))}`,
                            }),
                        ],
                    }),
                    el("span", {
                        style: {
                            padding: "4px 10px",
                            borderRadius: "20px",
                            fontSize: "0.75rem",
                            background: "#e3f2fd",
                            color: "#0088cc",
                        },
                        textContent: esc(String(job.job_id || job.id || "").slice(0, 8)),
                    }),
                ],
            }),
            renderProgressBar(progress, status),
            el("div", {
                style: { display: "flex", justifyContent: "space-between", alignItems: "center", gap: "8px" },
                children: [
                    progress > 0 && progress < 100 ? el("span", {
                        style: { fontSize: "0.8rem", color: "#666" },
                        textContent: `${progress.toFixed(0)}%`,
                    }) : null,
                    status === "downloading" ? el("button", {
                        style: {
                            background: "#f8f9fa",
                            border: "1px solid #eaeaea",
                            color: "#d63031",
                            borderRadius: "8px",
                            padding: "6px 12px",
                            fontSize: "0.85rem",
                            cursor: "pointer",
                        },
                        textContent: "Cancel",
                        onClick: () => {
                            api.cancelDownload(job.job_id || job.id).then(() => {
                                showToast("Download cancelled", "info");
                                render();
                            });
                        },
                    }) : null,
                    status === "completed" && job.file_path ? el("button", {
                        style: {
                            background: "#00b894",
                            color: "#fff",
                            border: "none",
                            borderRadius: "8px",
                            padding: "6px 12px",
                            fontSize: "0.85rem",
                            cursor: "pointer",
                        },
                        textContent: "Play",
                        onClick: () => {
                            const audio = new Audio(`${window.location.origin}/v1/file/${encodeURIComponent(job.file_path)}`);
                            audio.play().catch(() => showToast("Cannot play in this browser", "warning"));
                        },
                    }) : null,
                    status === "failed" ? el("button", {
                        style: {
                            background: "#f8f9fa",
                            border: "1px solid #eaeaea",
                            color: "#d63031",
                            borderRadius: "8px",
                            padding: "6px 12px",
                            fontSize: "0.85rem",
                            cursor: "pointer",
                        },
                        textContent: "Retry",
                        onClick: () => {
                            startDownload(job.url || job.title || "");
                        },
                    }) : null,
                ],
            }),
        ],
    });
}

// ---------------------------------------------------------------------------
// Favorites
// ---------------------------------------------------------------------------

async function renderFavorites(container) {
    clear(container);
    container.appendChild(renderPageHeader("Favorites", "Your saved favorites"));

    const favs = JSON.parse(localStorage.getItem("videl_favorites") || "[]");

    const addBtn = el("button", {
        style: {
            background: "linear-gradient(135deg, #0088cc, #005588)",
            color: "#fff",
            border: "none",
            padding: "10px 20px",
            borderRadius: "12px",
            fontWeight: "700",
            cursor: "pointer",
            marginBottom: "16px",
        },
        textContent: "+ Add Favorite",
        onClick: () => {
            const url = prompt("Enter media URL:");
            const title = prompt("Enter title (optional):");
            if (url) {
                favs.push({ url, title: title || "Untitled", added: Date.now() });
                localStorage.setItem("videl_favorites", JSON.stringify(favs));
                render();
            }
        },
    });
    container.appendChild(addBtn);

    const listDiv = el("div", { id: "favorites-list" });
    container.appendChild(listDiv);

    if (favs.length === 0) {
        listDiv.appendChild(renderEmptyState("⭐", "No favorites", "Add your favorite media URLs here", {
            text: "Add Favorite",
            onClick: () => {
                const url = prompt("Enter media URL:");
                if (url) {
                    favs.push({ url, title: "Untitled", added: Date.now() });
                    localStorage.setItem("videl_favorites", JSON.stringify(favs));
                    render();
                }
            },
        }));
    } else {
        favs.forEach((f, idx) => {
            listDiv.appendChild(el("div", {
                style: {
                    background: "#fff",
                    border: "1px solid #eaeaea",
                    borderRadius: "12px",
                    padding: "16px",
                    marginBottom: "12px",
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                },
                children: [
                    el("div", {
                        style: { flex: 1 },
                        children: [
                            el("div", { style: { fontWeight: "700", fontSize: "0.95rem" }, textContent: esc(f.title || "Untitled") }),
                            el("div", { style: { fontSize: "0.85rem", color: "#666", wordBreak: "break-all" }, textContent: esc(f.url) }),
                        ],
                    }),
                    el("div", {
                        style: { display: "flex", gap: "8px" },
                        children: [
                            el("button", {
                                style: { background: "#0088cc", color: "#fff", border: "none", borderRadius: "8px", padding: "8px 16px", fontSize: "0.85rem", cursor: "pointer" },
                                textContent: "Download",
                                onClick: () => startDownload(f.url),
                            }),
                            el("button", {
                                style: { background: "#f8f9fa", border: "1px solid #eaeaea", color: "#d63031", borderRadius: "8px", padding: "8px 16px", fontSize: "0.85rem", cursor: "pointer" },
                                textContent: "Remove",
                                onClick: () => {
                                    favs.splice(idx, 1);
                                    localStorage.setItem("videl_favorites", JSON.stringify(favs));
                                    render();
                                },
                            }),
                        ],
                    }),
                ],
            }));
        });
    }
}

// ---------------------------------------------------------------------------
// Settings
// ---------------------------------------------------------------------------

async function renderSettings(container) {
    clear(container);
    container.appendChild(renderPageHeader("Settings", "Configure your preferences"));

    const themeSelect = el("select", {
        style: { width: "100%", padding: "10px", border: "1px solid #eaeaea", borderRadius: "8px", fontSize: "0.9rem", marginBottom: "16px" },
        children: [
            el("option", { value: "system", textContent: "System" }),
            el("option", { value: "light", textContent: "Light" }),
            el("option", { value: "dark", textContent: "Dark" }),
        ],
    });
    themeSelect.value = localStorage.getItem("videl_theme") || "system";
    themeSelect.onchange = (e) => {
        localStorage.setItem("videl_theme", e.target.value);
        applyTheme(e.target.value);
    };

    container.appendChild(el("div", {
        style: { marginBottom: "20px" },
        children: [
            el("label", { style: { display: "block", fontSize: "0.9rem", color: "#666", marginBottom: "6px" }, textContent: "Theme" }),
            themeSelect,
        ],
    }));

    // Quality setting
    const qualitySelect = el("select", {
        style: { width: "100%", padding: "10px", border: "1px solid #eaeaea", borderRadius: "8px", fontSize: "0.9rem", marginBottom: "16px" },
        children: [
            el("option", { value: "best", textContent: "Best Quality" }),
            el("option", { value: "high", textContent: "High Quality" }),
            el("option", { value: "medium", textContent: "Medium Quality" }),
            el("option", { value: "low", textContent: "Low Quality" }),
        ],
    });
    qualitySelect.value = localStorage.getItem("videl_quality") || "best";
    qualitySelect.onchange = (e) => {
        localStorage.setItem("videl_quality", e.target.value);
        showToast(`Quality set to ${e.target.value}`, "success");
    };

    container.appendChild(el("div", {
        style: { marginBottom: "20px" },
        children: [
            el("label", { style: { display: "block", fontSize: "0.9rem", color: "#666", marginBottom: "6px" }, textContent: "Default Download Quality" }),
            qualitySelect,
        ],
    }));

    container.appendChild(renderButton("Sign out", () => {
        apiToken = "";
        localStorage.removeItem("videl_token");
        api.setToken(null);
        currentUser = null;
        nav("auth");
    }, { background: "#d63031" }));
}

// ---------------------------------------------------------------------------
// Admin
// ---------------------------------------------------------------------------

// ---------------------------------------------------------------------------
// Admin
// ---------------------------------------------------------------------------

async function renderAdmin(container) {
    clear(container);
    container.appendChild(renderPageHeader("Admin Panel", "Owner-only management"));

    try {
        const res = await api.ownerKeys();
        const keys = res.ok ? res.data : [];
        if (keys.length === 0) {
            container.appendChild(renderEmptyState("🔑", "No keys", "No API keys in the system"));
        } else {
            keys.forEach((k) => {
                container.appendChild(renderKeyCard(k));
            });
        }
    } catch {
        container.appendChild(renderEmptyState("⚠️", "Failed to load admin data", "Unable to access admin endpoints"));
    }

    // Health check
    try {
        const healthRes = await api.health();
        if (healthRes.ok) {
            const h = healthRes.data;
            container.appendChild(el("div", {
                style: { marginTop: "24px", padding: "16px", background: "#f8f9fa", borderRadius: "12px" },
                children: [
                    el("h3", { style: { margin: "0 0 12px", fontSize: "1rem", fontWeight: "800" }, textContent: "System Health" }),
                    el("p", { style: { fontSize: "0.9rem", color: "#666", margin: 0 }, textContent: `Status: ${h.status || "ok"} | Version: ${h.version || "unknown"}` }),
                ],
            }));
        }
    } catch { }
}

// ---------------------------------------------------------------------------
// Key result modal (for inline display)
// ---------------------------------------------------------------------------

function renderKeyResultModal() {
    const modal = el("div", {
        id: "key-result-modal",
        style: {
            display: "none",
            position: "fixed",
            top: 0, left: 0, right: 0, bottom: 0,
            background: "rgba(0,0,0,0.5)",
            alignItems: "center",
            justifyContent: "center",
            zIndex: "2000",
        },
        children: [
            el("div", {
                style: {
                    background: "#fff",
                    borderRadius: "16px",
                    padding: "24px",
                    width: "320px",
                    boxShadow: "0 20px 60px rgba(0,0,0,0.2)",
                    textAlign: "center",
                },
                children: [
                    el("h3", { style: { margin: "0 0 12px", fontSize: "1.1rem", fontWeight: "800" }, textContent: "API Key" }),
                    el("div", {
                        style: { marginBottom: "16px", fontFamily: "monospace", fontSize: "0.9rem", background: "#f8f9fa", padding: "12px", borderRadius: "8px", wordBreak: "break-all" },
                        id: "key-result-value",
                    }),
                    el("button", {
                        style: { background: "#0088cc", color: "#fff", border: "none", borderRadius: "8px", padding: "10px 24px", fontSize: "0.95rem", cursor: "pointer", width: "100%" },
                        textContent: "Copy & Close",
                        onClick: () => {
                            const val = document.getElementById("key-result-value").textContent;
                            navigator.clipboard?.writeText(val).then(() => showToast("Copied to clipboard", "success"));
                            document.getElementById("key-result-modal").style.display = "none";
                        },
                    }),
                ],
            }),
        ],
    });
    document.body.appendChild(modal);
    return modal;
}

// ---------------------------------------------------------------------------
// Toast container
// ---------------------------------------------------------------------------

function ensureToastContainer() {
    if (!document.getElementById("toast-container")) {
        const container = el("div", { id: "toast-container", style: { position: "fixed", bottom: "20px", left: "50%", transform: "translateX(-50%)", zIndex: "3000", display: "flex", flexDirection: "column", gap: "8px" } });
        document.body.appendChild(container);
    }
}

// ---------------------------------------------------------------------------
// Initialize
// ---------------------------------------------------------------------------

function init() {
    ensureToastContainer();
    applyTheme(localStorage.getItem("videl_theme") || "system");

    if (isTelegramWebApp()) {
        const user = getTelegramUser();
        if (user) {
            currentUser = user;
            nav("dashboard");
        } else {
            nav("auth");
        }
        initWebApp();
    } else {
        nav("auth");
    }

    window.addEventListener("online", () => { showToast("Back online", "success"); });
    window.addEventListener("offline", () => { showToast("You are offline", "warning"); });
    window.matchMedia?.("(prefers-color-scheme: dark)").addEventListener("change", () => {
        if (localStorage.getItem("videl_theme") === "system") {
            applyTheme("system");
        }
    });
}

init();

// Expose for debugging
window.__videl_nav = nav;
window.__videl_currentUser = currentUser;

// Error fallback: show error instead of blank screen
window.addEventListener("error", (e) => {
    const app = document.getElementById("app");
    if (!app) return;
    app.innerHTML = `
        <div style="padding:40px;text-align:center;font-family:sans-serif;">
            <h2 style="color:#d63031;">Videl-Api</h2>
            <p style="color:#666;">Something went wrong loading the app.</p>
            <p style="font-size:0.9rem;color:#999;">${esc(e.message || "Unknown error")}</p>
            <button onclick="location.reload()" style="padding:10px 20px;background:#0088cc;color:#fff;border:none;border-radius:8px;cursor:pointer;">Reload</button>
        </div>
    `;
});
