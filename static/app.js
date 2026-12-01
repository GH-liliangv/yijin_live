const state = { user: null, shops: [], products: [], lives: [], orders: [], view: "discover", authMode: "login" };
const glyphs = ["✳", "◌", "✦", "◇", "↗"];
let toastTimer;

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const escapeHtml = (value) => String(value ?? "").replace(/[&<>"']/g, (character) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[character]);
const priceText = (fen) => `¥${(Number(fen) / 100).toFixed(2)}`;

async function api(path, options = {}) {
  const response = await fetch(path, {
    credentials: "same-origin",
    ...options,
    headers: { ...(options.body ? { "Content-Type": "application/json" } : {}), ...options.headers },
  });
  const payload = await response.json();
  if (!response.ok) throw new Error(payload.error || "请求失败，请稍后重试");
  return payload;
}

function toast(message) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => element.classList.remove("show"), 2800);
}

function formData(form) {
  return Object.fromEntries(new FormData(form).entries());
}

function showView(name) {
  if (!["discover", "live", "shop", "orders", "account"].includes(name)) return;
  state.view = name;
  $$(".view").forEach((view) => view.classList.toggle("active", view.id === `view-${name}`));
  $$(".nav-link").forEach((link) => link.classList.toggle("active", link.dataset.view === name));
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function productCard(product, index) {
  const canBuy = product.stock > 0 && (!state.user || !state.shops.some((shop) => shop.owner_user_id === state.user.id && shop.id === product.shop_id));
  return `<article class="product-card">
    <div class="product-art"><span class="product-glyph">${glyphs[index % glyphs.length]}</span></div>
    <div class="product-info">
      <h3>${escapeHtml(product.title)}</h3>
      <p>${escapeHtml(product.description || product.shop_name)}</p>
      <div class="product-meta"><span class="price"><small>￥</small>${(product.price_fen / 100).toFixed(2)}</span><span class="stock">余 ${product.stock} 件</span></div>
      ${canBuy ? `<button class="buy-button" data-buy="${product.id}">加入订单 <span aria-hidden="true">↗</span></button>` : `<button class="buy-button" disabled>${product.stock ? "店主无法购买自己的商品" : "暂时售罄"}</button>`}
    </div>
  </article>`;
}

function liveCard(live, index, controls = false) {
  const isLive = live.status === "live";
  const statusLabel = { live: "LIVE NOW", scheduled: "UP NEXT", ended: "ENDED" }[live.status];
  const action = controls && live.owner_user_id === state.user?.id && live.status !== "ended"
    ? `<button class="card-enter" data-live-action="${isLive ? "end" : "start"}" data-live-id="${live.id}" aria-label="${isLive ? "结束直播" : "开始直播"}">${isLive ? "■" : "↗"}</button>`
    : `<span class="card-enter" aria-hidden="true">${glyphs[index % glyphs.length]}</span>`;
  return `<article class="live-card">
    <div class="card-kicker">${isLive ? '<span class="live-dot"></span>' : ""}${statusLabel}</div>
    <div class="card-bottom"><h3>${escapeHtml(live.title)}</h3><p>${escapeHtml(live.shop_name)} · ${live.status === "ended" ? "直播已结束" : "走进直播间看看"}</p></div>
    ${action}
  </article>`;
}

function renderDiscover() {
  const activeLives = state.lives.filter((live) => live.status !== "ended");
  $("#discover-lives").innerHTML = activeLives.length
    ? activeLives.slice(0, 3).map((live, index) => liveCard(live, index)).join("")
    : `<div class="empty-state"><span class="empty-mark">◌</span><p>下一场分享，等你来开启。</p></div>`;
  $("#discover-products").innerHTML = state.products.length
    ? state.products.slice(0, 3).map(productCard).join("")
    : `<div class="empty-state"><span class="empty-mark">✳</span><p>第一件好物，正在等待被发现。</p></div>`;
}

function renderLive() {
  const list = $("#live-list");
  const upcoming = state.lives.filter((live) => live.status !== "ended");
  list.innerHTML = upcoming.map((live, index) => liveCard(live, index, true)).join("");
  $("#live-empty").hidden = upcoming.length > 0;
  const ownedShop = state.shops.find((shop) => shop.owner_user_id === state.user?.id);
  const panel = $("#live-owner-panel");
  panel.hidden = !ownedShop;
  if (ownedShop) {
    const mine = state.lives.filter((live) => live.shop_id === ownedShop.id);
    panel.innerHTML = `<h2>开启一场分享</h2><p>创建场次后可开始或结束直播。当前版本提供直播场次管理，尚未接入音视频推流。</p>
      <div class="owner-tools single">
        <form class="form-stack" id="live-form">
          <label>直播标题<input name="title" maxlength="100" required placeholder="这一场，想和大家分享什么？"></label>
          <button class="button button-accent" type="submit">预约直播场次 →</button>
        </form>
      </div>
      ${mine.length ? `<p class="owner-live-note">你的场次：${mine.length} 场</p>` : ""}`;
  } else {
    panel.hidden = true;
  }
}

function renderShops() {
  $("#shop-list").innerHTML = state.shops.map((shop, index) => `
    <article class="shop-card">
      <span class="shop-number">Y / ${String(index + 1).padStart(2, "0")}</span>
      <h3>${escapeHtml(shop.name)}</h3>
      <p>${escapeHtml(shop.description || `${shop.owner_name} 的小店 · ${shop.product_count} 件好物`)}</p>
      <button class="text-link" data-shop-products="${shop.id}">看看店铺好物 <span>↗</span></button>
    </article>`).join("");
  $("#shop-products").innerHTML = state.products.length
    ? state.products.map(productCard).join("")
    : `<div class="empty-state"><span class="empty-mark">✳</span><p>店铺商品正在准备中。</p></div>`;
  $("#shop-empty").hidden = state.shops.length > 0;
  const shop = state.shops.find((item) => item.owner_user_id === state.user?.id);
  const panel = $("#shop-owner-panel");
  const cta = $("#shop-cta");
  const emptyCta = $("#shop-empty-cta");
  cta.textContent = shop ? "管理店铺 ↓" : "开始经营 ↗";
  emptyCta.textContent = shop ? "去管理商品 →" : "开设我的店铺 →";
  panel.hidden = !state.user;
  if (!state.user) {
    panel.hidden = true;
  } else if (!shop) {
    panel.innerHTML = `<h2>开设你的第一家店铺</h2><p>用一个好名字，开始认真经营。</p>
      <form class="form-stack" id="shop-form">
        <label>店铺名称<input name="name" maxlength="60" required placeholder="给你的小店起个名字"></label>
        <label>店铺介绍<textarea name="description" maxlength="500" placeholder="说说你的小店有什么特别"></textarea></label>
        <button class="button button-accent" type="submit">创建我的店铺 →</button>
      </form>`;
  } else {
    const ownProducts = state.products.filter((product) => product.shop_id === shop.id);
    panel.innerHTML = `<h2>${escapeHtml(shop.name)} · 店铺管理</h2><p>上架商品，分享你的精选好物。</p>
      <div class="owner-tools">
        <form class="form-stack" id="product-form">
          <h3>上架新商品</h3>
          <label>商品名称<input name="title" maxlength="100" required placeholder="商品名称"></label>
          <label>商品介绍<textarea name="description" maxlength="1000" placeholder="商品亮点与介绍"></textarea></label>
          <label>售价（元）<input name="price_yuan" type="number" min="0.01" step="0.01" required placeholder="例如 49.90"></label>
          <label>库存<input name="stock" type="number" min="0" max="1000000" step="1" required value="10"></label>
          <button class="button button-accent" type="submit">上架商品 →</button>
        </form>
        <div><h3>在售商品 · ${ownProducts.length}</h3>
          ${ownProducts.length ? ownProducts.map((product) => `<p class="owner-product-row">${escapeHtml(product.title)} <span>${priceText(product.price_fen)} · 库存 ${product.stock}</span></p>`).join("") : `<p>还没有上架商品。</p>`}
        </div>
      </div>`;
  }
}

function renderOrders() {
  const orders = $("#orders-list");
  orders.innerHTML = state.orders.map((order) => {
    const statusText = order.status === "pending_payment" ? "待支付" : "已取消";
    return `<article class="order-card">
      <div><h3>${escapeHtml(order.product_title)} · ${escapeHtml(order.shop_name)}</h3>
        <p>订单 #${order.id} · ${order.viewer_role === "seller" ? "店铺收到的订单" : "我的购买"} · ${new Date(order.created_at).toLocaleString("zh-CN")}</p></div>
      <div class="order-side"><span class="price">${priceText(order.total_fen)}</span><span class="order-status ${order.status}">${statusText}</span>
        ${order.status === "pending_payment" && order.viewer_role === "buyer" ? `<button class="text-link" data-cancel-order="${order.id}">取消</button>` : ""}</div>
    </article>`;
  }).join("");
  $("#orders-empty").hidden = state.orders.length > 0;
}

function renderAccount() {
  const element = $("#account-content");
  if (!state.user) {
    element.innerHTML = `<h2>你的亿锦，从这里开始</h2><p>注册一个账号，即可开店、发布直播场次与下单。</p>
      <button class="button button-accent" id="account-login">登录 / 创建账号 →</button>`;
    return;
  }
  const shop = state.shops.find((item) => item.owner_user_id === state.user.id);
  element.innerHTML = `<span class="eyebrow">SIGNED IN AS</span><h2>${escapeHtml(state.user.display_name)}</h2>
    <p>账号 @${escapeHtml(state.user.username)}${shop ? ` · 店铺「${escapeHtml(shop.name)}」` : " · 还没有开设店铺"}</p>
    <button class="button button-dark" id="account-logout">退出登录</button>`;
}

function render() {
  $("#user-greeting").textContent = state.user ? `你好，${state.user.display_name}` : "";
  $("#account-button").textContent = state.user ? "我的账号" : "登录 / 注册";
  renderDiscover();
  renderLive();
  renderShops();
  renderOrders();
  renderAccount();
}

async function refresh() {
  const [me, shops, products, lives] = await Promise.all([
    api("/api/me"), api("/api/shops"), api("/api/products"), api("/api/lives"),
  ]);
  state.user = me.user;
  state.shops = shops.shops;
  state.products = products.products;
  state.lives = lives.lives;
  if (state.user) {
    const orders = await api("/api/orders");
    state.orders = orders.orders;
  } else {
    state.orders = [];
  }
  render();
}

function setAuthMode(mode) {
  state.authMode = mode;
  const registering = mode === "register";
  $("#auth-title").textContent = registering ? "创建你的账号" : "登录亿锦";
  $("#auth-subtitle").textContent = registering ? "从一间小店、一场分享开始。" : "回来继续发现好物与好内容。";
  $("#display-name-field").hidden = !registering;
  $("#auth-submit").textContent = registering ? "创建账号 →" : "登录 →";
  $("#auth-form").elements.password.autocomplete = registering ? "new-password" : "current-password";
  $$(".auth-tab").forEach((button) => button.classList.toggle("active", button.dataset.authMode === mode));
}

function openAuth() {
  setAuthMode("login");
  $("#auth-dialog").showModal();
}

document.addEventListener("click", async (event) => {
  const nav = event.target.closest("[data-view]");
  if (nav) showView(nav.dataset.view);
  const go = event.target.closest("[data-go]");
  if (go) showView(go.dataset.go);
  if (event.target.closest("#account-button")) {
    if (state.user) showView("account");
    else openAuth();
  }
  const authTab = event.target.closest("[data-auth-mode]");
  if (authTab) setAuthMode(authTab.dataset.authMode);
  if (event.target.closest("#account-login")) openAuth();
  if (event.target.closest("#shop-cta") || event.target.closest("#shop-empty-cta")) {
    if (!state.user) {
      openAuth();
      return;
    }
    if (state.shops.some((shop) => shop.owner_user_id === state.user.id)) {
      $("#shop-owner-panel").scrollIntoView({ behavior: "smooth", block: "center" });
    } else {
      $("#shop-form")?.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }
  const shopProducts = event.target.closest("[data-shop-products]");
  if (shopProducts) {
    showView("shop");
    const filtered = state.products.filter((product) => product.shop_id === Number(shopProducts.dataset.shopProducts));
    $("#shop-products").innerHTML = filtered.length
      ? filtered.map(productCard).join("")
      : `<div class="empty-state"><p>这家店还没有上架商品。</p></div>`;
    $(".shop-products-section").scrollIntoView({ behavior: "smooth", block: "start" });
  }
  const buy = event.target.closest("[data-buy]");
  if (buy) {
    if (!state.user) {
      openAuth();
      return;
    }
    try {
      await api("/api/orders", { method: "POST", body: JSON.stringify({ product_id: Number(buy.dataset.buy), quantity: 1 }) });
      await refresh();
      toast("订单已创建。当前版本尚未接入在线支付。");
      showView("orders");
    } catch (error) { toast(error.message); }
  }
  const liveAction = event.target.closest("[data-live-action]");
  if (liveAction) {
    try {
      await api(`/api/lives/${liveAction.dataset.liveId}/${liveAction.dataset.liveAction}`, { method: "POST", body: "{}" });
      await refresh();
      toast(liveAction.dataset.liveAction === "start" ? "直播场次已开始。音视频推流尚未接入。" : "直播场次已结束。");
    } catch (error) { toast(error.message); }
  }
  const cancel = event.target.closest("[data-cancel-order]");
  if (cancel && window.confirm("确定取消这笔待处理订单吗？库存将恢复。")) {
    try {
      await api(`/api/orders/${cancel.dataset.cancelOrder}/cancel`, { method: "POST", body: "{}" });
      await refresh();
      toast("订单已取消，商品库存已恢复。");
    } catch (error) { toast(error.message); }
  }
  if (event.target.closest("#account-logout")) {
    try {
      await api("/api/auth/logout", { method: "POST", body: "{}" });
      await refresh();
      toast("已退出登录");
      showView("discover");
    } catch (error) { toast(error.message); }
  }
});

document.addEventListener("submit", async (event) => {
  const form = event.target;
  try {
    if (form.id === "auth-form") {
      event.preventDefault();
      const values = formData(form);
      const endpoint = state.authMode === "register" ? "/api/auth/register" : "/api/auth/login";
      await api(endpoint, { method: "POST", body: JSON.stringify(values) });
      $("#auth-dialog").close();
      form.reset();
      await refresh();
      toast(state.authMode === "register" ? "账号创建成功，欢迎来到亿锦。" : "登录成功，欢迎回来。");
      return;
    }
    if (form.id === "shop-form") {
      event.preventDefault();
      await api("/api/shops", { method: "POST", body: JSON.stringify(formData(form)) });
      await refresh();
      toast("店铺创建成功，可以开始上架商品了。");
      return;
    }
    if (form.id === "product-form") {
      event.preventDefault();
      const values = formData(form);
      const price = Number(values.price_yuan);
      if (!Number.isFinite(price) || price <= 0 || Math.round(price * 100) <= 0) throw new Error("请输入有效的商品价格");
      await api("/api/products", {
        method: "POST",
        body: JSON.stringify({
          title: values.title, description: values.description,
          price_fen: Math.round(price * 100), stock: Number(values.stock),
        }),
      });
      await refresh();
      toast("商品已上架。");
      return;
    }
    if (form.id === "live-form") {
      event.preventDefault();
      await api("/api/lives", { method: "POST", body: JSON.stringify(formData(form)) });
      await refresh();
      toast("直播场次已创建，可以开始直播。");
    }
  } catch (error) {
    toast(error.message);
  }
});

async function start() {
  try {
    await refresh();
  } catch (error) {
    toast(error.message);
  }
}

start();
