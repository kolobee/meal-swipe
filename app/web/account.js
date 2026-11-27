"use strict";

const account = (() => {
  let user = null, revision = 0, lastPlan = "", register = false;
  const get = id => document.getElementById(id);
  const message = text => { get("account-message").textContent = text; };
  get("android-connection").hidden = !navigator.userAgent.includes("MealSwipeAndroid/");

  async function request(path, options = {}) {
    const response = await fetch("/api/v1/account" + path, {cache: "no-store", ...options});
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Проверьте логин и пароль (от 8 символов).");
    return data;
  }

  function selectMode(create) {
    register = create;
    get("login-tab").setAttribute("aria-pressed", String(!create));
    get("register-tab").setAttribute("aria-pressed", String(create));
    get("account-submit").textContent = create ? "Создать аккаунт" : "Войти";
    get("account-password").autocomplete = create ? "new-password" : "current-password";
    message("");
  }

  function changedSession() {
    try { localStorage.setItem("meal-swipe-session-change", String(Date.now())); } catch {}
    location.reload();
  }
  window.addEventListener("storage", e => { if (e.key === "meal-swipe-session-change") location.reload(); });
  window.addEventListener("pageshow", e => { if (e.persisted) location.reload(); });
  get("login-tab").onclick = () => selectMode(false);
  get("register-tab").onclick = () => selectMode(true);
  get("account-form").onsubmit = async event => {
    event.preventDefault();
    const submit = get("account-submit");
    submit.disabled = true;
    try {
      if (!window.isSecureContext) throw new Error("Для входа откройте HTTPS-адрес приложения.");
      await request(register ? "/register" : "/login", {method: "POST", headers: {"Content-Type":"application/json"},
        body: JSON.stringify({login:get("account-login").value.trim(), password:get("account-password").value})});
      changedSession();
    } catch (err) { message(err.message); } finally { submit.disabled = false; }
  };
  get("logout").onclick = async () => {
    try { await request("/logout", {method:"POST"}); changedSession(); } catch (err) { message(err.message); }
  };

  return {
    async open() {
      const data = await request("");
      user = data.user;
      revision = data.revision || 0;
      get("account-form").hidden = Boolean(user);
      get("account-profile").hidden = !user;
      get("profile-login").textContent = user || "";
      return user ? {...defaults, ...data.plan} : recover();
    },
    baseline(plan) { lastPlan = JSON.stringify(plan); },
    async save(plan) {
      const snapshot = JSON.stringify(plan);
      if (user && snapshot !== lastPlan) {
        const data = await request("/plan", {method:"PUT", headers:{"Content-Type":"application/json", "X-Plan-Owner":user},
          body:JSON.stringify({revision, plan})});
        revision = data.revision;
      } else if (!user) {
        try { localStorage.setItem(storageKey, snapshot); } catch {}
      }
      lastPlan = snapshot;
    },
    summary(plan) {
      if (user) get("profile-summary").textContent = "Бюджет на " + (plan.period === "day" ? "день" : "неделю")
        + " · " + price(plan.budget) + ". Блюд в корзине · " + currentSelection(plan).accepted.length + ".";
    }
  };
})();
