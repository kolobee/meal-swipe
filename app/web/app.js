"use strict";

const byId = id => document.getElementById(id);
const form = byId("settings-form");
const deck = document.querySelector(".deck");
const storageKey = "meal-swipe-plan-v1";
const money = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB", maximumFractionDigits: 2 });
const grams = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
const plurals = new Intl.PluralRules("ru-RU");
const priceDate = new Intl.DateTimeFormat("ru-RU", { dateStyle: "short", timeStyle: "short" });
const labels = { kcal: "ккал", protein: "Белки, г", fat: "Жиры, г", carbs: "Углеводы, г" };
const unitLabels = { g: "г", ml: "мл", pc: "шт." };
const defaults = {
  budget: 1000, period: "day", mode: "catalog", storeIds: null, storeLabels: {}, pantry: [],
  recipeId: null, recipeSource: "themealdb", cursor: null, seen: [], selections: {}
};

function recover() {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey));
    if (saved && Number.isFinite(saved.budget) && saved.budget > 0 && saved.budget <= 1000000
        && ["day", "week"].includes(saved.period) && ["demo", "catalog", "vkusvill"].includes(saved.mode)
        && typeof saved.selections === "object" && saved.selections) {
      const { storeId, ...plan } = saved;
      const storeIds = plan.storeIds ?? (typeof storeId === "string" ? (storeId ? { lenta: storeId } : {}) : null);
      return { ...defaults, ...plan, storeIds, mode: saved.mode === "vkusvill" ? "catalog" : saved.mode };
    }
  } catch (_) {
    return defaults;
  }
  return defaults;
}

let state = {...defaults};
let result = null;
let pending = false;
let gesture = null;
let upcomingPhotos = [];
let retailers = new Map();
let locating = false;
let refreshTimer, refreshInFlight = false;
const checkedPrices = new Map();

const storeName = id => retailers.get(id)?.name || result?.stores?.[id]?.name || id;
const translationLabels = {
  machine: "машинный перевод", partial: "частичный перевод", reviewed: "проверенный перевод",
};

function readStoreIds() {
  const storeIds = { ...state.storeIds };
  for (const input of byId("retailer-fields").querySelectorAll("input")) {
    const id = input.dataset.retailer;
    const value = input.value.trim();
    if (value) storeIds[id] = value;
    else delete storeIds[id];
  }
  return retailers.size || state.storeIds ? storeIds : null;
}

function priceScope(storeIds) {
  return storeIds === null ? {} : { store_ids: storeIds };
}

function readStoreLabels() {
  const labels = { ...state.storeLabels };
  for (const field of byId("retailer-fields").children) {
    const input = field.querySelector("input");
    const branch = field.querySelector("select").selectedOptions[0];
    if (branch?.value === input.value.trim() && branch.dataset.address) {
      labels[input.dataset.retailer] = { id: branch.value, address: branch.dataset.address };
    } else if (labels[input.dataset.retailer]?.id !== input.value.trim()) {
      delete labels[input.dataset.retailer];
    }
  }
  return labels;
}

function selectionKey(next) {
  const base = next.period + ":" + next.mode;
  return next.mode === "catalog" && next.recipeSource !== "themealdb" ? base + ":" + next.recipeSource : base;
}

function currentSelection(next = state) {
  const saved = next.selections[selectionKey(next)];
  return {
    accepted: Array.isArray(saved?.accepted) ? saved.accepted.slice(0, 20) : [],
    skipped: Array.isArray(saved?.skipped) ? saved.skipped.slice(-100) : []
  };
}

function price(value) {
  return value == null ? "—" : money.format(Number(value));
}

function ageLabel(item) {
  if (!item.stale) return "";
  const checked = item.fetched_at && new Date(item.fetched_at);
  return (item.available === false ? " · нет в наличии, последняя цена" : " · последняя известная цена") + (checked && !Number.isNaN(+checked) ? " (" + priceDate.format(checked) + ")" : "");
}

function storeBadge(source) {
  const badge = element("span", storeName(source));
  badge.className = "store-badge";
  badge.dataset.store = source;
  return badge;
}

function ingredientRow(item) {
  const quantity = value => grams.format(value) + " " + unitLabels[item.unit];
  const amount = item.amount == null ? item.quantity || item.original_quantity || ""
    : (item.estimated ? "≈ " : "") + quantity(item.amount);
  const row = element("li");
  const heading = element("div");
  heading.className = "ingredient-heading";
  heading.append(element("strong", item.name), element("span", amount));
  row.append(heading);
  if (item.analysis_note) row.append(element("small", item.analysis_note));
  if (item.included === false) {
    row.append(element("small", "Вне расчёта"));
    return row;
  }
  const home = Number(item.home_amount || 0);
  if (home) row.append(element("small", "Из дома · " + quantity(home)));
  if (item.reason) {
    const message = item.reason === "unsupported_measure" ? "Неизвестно количество для расчёта" : "Не нашли продукт с ценой в каталоге";
    row.append(element("small", message + " · учтено 0 ₽"));
    if (item.model_rub_per_100) row.append(element("small", "Ориентир модели · " + price(item.model_rub_per_100) + " за 100 " + unitLabels[item.reference_unit]));
  }
  if (item.source && item.source !== "demo" && (!home || Number(item.needed_amount) > 0)) {
    row.append(storeBadge(item.source), element("span", " " + item.product_name));
  }
  if (!item.reason && item.needed_amount != null && Number(item.needed_amount) > 0) {
    const delta = item.incremental_purchase_cost ?? item.cost;
    if (item.price_estimated) {
      const source = item.estimate_source === "catalog_average" ? "средняя по базе, товаров: " + item.estimate_samples : "оценка локальной модели";
      row.append(element("small", "≈ " + price(delta) + " за " + quantity(item.needed_amount) + " · " + source
        + " (" + price(item.estimate_per_100) + " за 100 " + unitLabels[item.reference_unit] + ") · фасовка неизвестна"));
    } else {
      row.append(element("small", "Для рецепта из закупки · " + quantity(item.needed_amount)
        + " · к оплате " + price(delta) + ageLabel(item)));
    }
  }
  if (item.usage === "frying_oil") row.append(element("small", "Для фритюра"));
  if (item.offers?.length) {
    const alternatives = element("details");
    alternatives.append(element("summary", "Цены магазинов без учёта запасов"));
    for (const offer of item.offers) {
      const option = element("div");
      option.className = "store-offer";
      option.append(storeBadge(offer.source), element("span", offer.product_name),
        element("strong", price(offer.purchase_cost) + ageLabel(offer)));
      alternatives.append(option);
    }
    row.append(alternatives);
  }
  if (item.nutrition) {
    const sources = { usda_fdc: "справочник USDA", local_model: "оценка локальной модели", catalog_average: "среднее по этикеткам из базы", openfoodfacts: "Open Food Facts по штрихкоду" };
    const details = Object.entries(item.nutrition_measures || {}).map(([source, measure]) => {
      const label = sources[source] || "данные товара — " + storeName(source);
      return label + " · " + grams.format(measure.amount) + " " + unitLabels[measure.unit];
    });
    if (details.length) row.append(element("small", "КБЖУ — " + details.join(", ") + (item.nutrition_estimated ? " · оценка" : "")));
  }
  return row;
}

function element(tag, content) {
  const node = document.createElement(tag);
  if (content !== undefined) node.textContent = content;
  return node;
}

function nutritionCaption(meal) {
  const scope = meal.nutrition_scope === "serving" ? "КБЖУ на порцию" : "КБЖУ на весь рецепт";
  const servings = meal.nutrition_scope === "recipe"
    ? (meal.servings ? " · порций " + meal.servings : " · число порций не указано") : "";
  const coverage = meal.nutrition_coverage;
  const complete = coverage ? Math.min(...Object.values(coverage.fields)) : 0;
  if (meal.nutrition_notes?.includes("frying_oil_absorption_unknown")) {
    return scope + servings + ". Частичный расчёт без масла из фритюра. Сколько его впиталось, неизвестно."
      + (coverage && complete < coverage.ingredients - 1
        ? " Полные данные для " + complete + " из " + coverage.ingredients + " ингредиентов." : "");
  }
  if (coverage && complete < coverage.ingredients) {
    return scope + servings + ". Полные данные для " + complete + " из " + coverage.ingredients + " ингредиентов.";
  }
  return scope + servings + (meal.nutrition_estimated ? " · оценка." : ".");
}

function setBusy(active) {
  pending = active;
  deck.setAttribute("aria-busy", String(active));
  for (const button of document.querySelectorAll("main button:not(#account button), #stores input, #stores select, #settings-form input, #settings-form select, #pantry-form input, #pantry-form select")) {
    button.disabled = active || locating;
  }
  byId("locate").disabled = active || locating;
  byId("accept").disabled = active || locating || Boolean(result?.recommendations[0]?.over_budget);
}

function showPhoto(meal, upcoming) {
  const source = meal.source || "demo";
  photo.dataset.dish = meal.photo;
  photo.dataset.source = source;
  const url = meal.image_url || "";
  if (photo.dataset.url !== url) {
    photo.dataset.url = url;
    const image = new Image();
    image.id = "meal-image";
    image.alt = "";
    image.draggable = false;
    image.hidden = true;
    const status = byId("photo-status");
    status.hidden = !url;
    status.textContent = "Фото загружается…";
    let backup = meal.original_image_url;
    image.onload = () => {
      if (!image.isConnected) return;
      status.hidden = true;
      image.hidden = false;
    };
    image.onerror = () => {
      if (!image.isConnected) return;
      if (backup && backup !== image.src) {
        image.src = backup;
        backup = null;
        return;
      }
      delete photo.dataset.url;
      status.textContent = "Фото недоступно";
    };
    byId("meal-image").replaceWith(image);
    if (url) image.src = url;
  }
  if (!url && source !== "demo") {
    byId("photo-status").hidden = false;
    byId("photo-status").textContent = "Фото недоступно";
  } else if (source === "demo") {
    byId("photo-status").hidden = true;
  }
  const queue = upcoming.slice(0, 2).map(next => next.image_url).filter(Boolean);
  upcomingPhotos = queue.map(nextUrl => {
    const cached = upcomingPhotos.find(item => item.url === nextUrl);
    if (cached) return cached;
    const image = new Image();
    image.fetchPriority = "low";
    image.src = nextUrl;
    return { url: nextUrl, image };
  });
}

function renderPantry(items) {
  byId("pantry-empty").hidden = items.length > 0;
  byId("pantry-list").replaceChildren(...items.map(item => {
    const row = element("li");
    const remove = element("button", "×");
    remove.type = "button";
    remove.className = "remove";
    remove.setAttribute("aria-label", "Убрать из запасов " + item.name);
    remove.onclick = () => updatePantry(items.filter(entry => entry !== item));
    row.append(element("span", item.name + " · " + grams.format(item.amount) + " " + unitLabels[item.unit]), remove);
    return row;
  }));
}

async function updatePantry(pantry) {
  if (pending || locating) return;
  await load({ ...state, pantry, cursor: null, seen: [] }, "Домашние запасы обновлены.");
  byId("pantry-status").textContent = state.pantry === pantry ? "Запасы сохранены." : "Не удалось сохранить. Попробуйте ещё раз.";
}

const pantryProduct = byId("pantry-product");
pantryProduct.onchange = () => {
  const saved = state.pantry.find(item => item.name === pantryProduct.value);
  byId("pantry-unit").value = saved?.unit || pantryProduct.selectedOptions[0].dataset.unit || "g";
  byId("pantry-amount").value = saved?.amount ?? "";
};
byId("pantry-form").onsubmit = event => {
  event.preventDefault();
  const item = { name: pantryProduct.value, unit: byId("pantry-unit").value, amount: byId("pantry-amount").valueAsNumber };
  const others = state.pantry.filter(entry => entry.name !== item.name || entry.unit !== item.unit);
  updatePantry([...others, item]);
};
async function loadPantryProducts() {
  try {
    const response = await fetch("/api/v1/pantry/ingredients");
    if (!response.ok) throw new Error();
    for (const { name, unit } of await response.json()) {
      const option = element("option", name);
      option.value = name;
      option.dataset.unit = unit;
      pantryProduct.append(option);
    }
  } catch {
    byId("pantry-status").textContent = "Список продуктов не загрузился. Обновите страницу.";
  }
}

function render(result, state) {
  clearTimeout(refreshTimer);
  account.summary(state);
  byId("budget-toggle").textContent = price(state.budget) + (state.period === "day" ? " / день" : " / неделя") + " · Изменить";
  renderPantry(state.pantry);
  const meal = result.recommendations[0];
  const basket = result.accepted;
  const count = result.recommendations.length;
  const countLabel = { one: "блюдо", few: "блюда", many: "блюд", other: "блюд" };
  byId("count").textContent = count ? count + " " + countLabel[plurals.select(count)]
    + (state.mode === "catalog" ? " в подборке" : "") : "";
  byId("next-recipes").hidden = !result.next_cursor;
  byId("remaining").textContent = price(result.remaining);
  byId("spent").textContent = result.spent === null ? "Цена выбранных блюд пока неизвестна"
    : (state.mode === "catalog" ? "Закупка " : "") + (basket.some(dish => dish.price_estimated) ? "≈ " : "") + price(result.spent) + " из " + price(result.budget);
  byId("plan-used").hidden = state.mode !== "catalog";
  byId("plan-used").textContent = result.used_cost == null ? "Полный расход по рецептам неизвестен"
    : "Расход по рецептам " + price(result.used_cost);
  byId("progress").max = Number(result.budget);
  byId("progress").value = Math.min(Number(result.spent || 0), Number(result.budget));
  byId("clear-cart").hidden = !currentSelection(state).accepted.length;
  byId("plan-empty").hidden = basket.length > 0;
  byId("source-note").textContent = state.mode === "demo"
    ? "В демонстрации используются примерные цены и КБЖУ."
    : [result.source_name, ...Object.entries(result.stores)
        .filter(([id, store]) => retailers.get(id)?.pricing_enabled || store.status !== "unavailable")
        .map(([id]) => storeName(id))].join(" · ");
  byId("plan-note").textContent = state.mode === "demo"
    ? "Считаем стоимость использованных ингредиентов на одну порцию."
    : "Бюджет списывает закупку упаковками. Остатки одного и того же товара используются в следующих рецептах.";
  byId("saved").replaceChildren(...basket.map(dish => {
    const row = element("li");
    const label = element("div", dish.name);
    label.append(element("span", state.mode === "catalog"
      ? price(dish.incremental_purchase_cost) + " закупка · " + (dish.used_cost == null ? "расход неизвестен" : price(dish.used_cost) + " расход")
        + (dish.price_estimated ? " · есть ориентировочные цены" : "")
        + (dish.partial_price ? " · неполная сумма" : "")
        + (dish.stale ? " · по сохранённым ценам" : "")
      : price(dish.price)));
    const remove = element("button", "×");
    remove.type = "button";
    remove.className = "remove";
    remove.setAttribute("aria-label", "Убрать из плана: " + dish.name);
    remove.addEventListener("click", () => decide("remove", dish.id));
    row.append(label, remove);
    return row;
  }));
  byId("card").hidden = !meal;
  byId("actions").hidden = !meal;
  byId("empty").hidden = Boolean(meal);
  byId("restore").hidden = !currentSelection(state).skipped.length;
  const warnings = [];
  if (result.missing_prices.length) warnings.push("Цена не рассчитана для блюд: " + result.missing_prices.join(", ") + ".");
  if (result.errors.some(error => error.source === result.source)) warnings.push("Некоторые рецепты не загрузились из библиотеки.");
  for (const [id, store] of Object.entries(result.stores)) {
    if (store.status === "degraded" || (store.status === "unavailable" && retailers.get(id)?.pricing_enabled)) {
      warnings.push(storeName(id) + " · " + (store.status === "degraded" ? "часть цен недоступна." : store.detail));
    }
  }
  byId("network-note").textContent = warnings.join(" ");
  if (!meal) {
    byId("empty-title").textContent = result.next_cursor ? "На этой странице подходящих блюд нет" : "Подборка закончилась";
    byId("empty-text").textContent = result.next_cursor
      ? "Нажмите «Ещё блюда», чтобы проверить следующие рецепты."
      : "Можно изменить бюджет, вернуть пропущенные блюда или открыть каталог рецептов.";
    return;
  }
  showPhoto(meal, result.recommendations.slice(1));
  const live = meal.price_scope === "recipe";
  byId("accept").disabled = pending || locating || Boolean(meal.over_budget);
  byId("accept").lastChild.textContent = meal.over_budget ? " Сверх бюджета" : " В план";
  const mainPrice = live ? meal.incremental_purchase_cost : meal.price;
  byId("photo").setAttribute("aria-label", meal.name + ", " + price(mainPrice) + (live ? " закупка" : " за порцию"));
  byId("cost").textContent = (meal.price_estimated ? "≈ " : "") + price(mainPrice) + (live ? " · закупка" : " / порция");
  byId("meal-used").hidden = !live;
  byId("meal-used").textContent = live
    ? (meal.used_cost == null ? "Полный расход неизвестен" : "Расход " + price(meal.used_cost))
      + (meal.analysis_status === "pending" ? " · ингредиенты в очереди на разбор ИИ" : "")
      + (meal.price_estimated ? " · есть ориентировочные цены" : "")
      + (meal.partial_price ? " · часть ингредиентов учтена по 0 ₽" : "")
      + (meal.stale ? " · по последним известным ценам" : "") : "";
  byId("dish-name").textContent = meal.name;
  byId("meta").textContent = live
    ? [result.source_name, translationLabels[meal.translation_status]].filter(Boolean).join(" · ")
    : meal.category + " · " + meal.minutes + " мин";
  byId("nutrition-note").hidden = false;
  byId("nutrition-note").textContent = nutritionCaption(meal);
  byId("nutrition").replaceChildren(...Object.keys(labels).map(key => {
    const item = element("div");
    const amount = meal.nutrition?.[key] ?? meal.partial_nutrition?.[key];
    const indicator = meal.nutrition?.[key] == null || meal.nutrition_estimated ? "≈ " : "";
    item.append(element("dt", labels[key]), element("dd", amount == null ? "—" : indicator + grams.format(amount)));
    return item;
  }));
  byId("details").open = false;
  byId("detail-status").textContent = "";
  renderDetails(meal);
  if (live) schedulePriceRefresh();
}

function schedulePriceRefresh() {
  clearTimeout(refreshTimer);
  const meal = result?.recommendations[0];
  if (refreshInFlight || !meal || state.mode !== "catalog" || byId("plan").hidden || document.hidden) return;
  const key = JSON.stringify([state.recipeSource, meal.id, state.storeIds]);
  if ((checkedPrices.get(key) || 0) > Date.now()) return;
  refreshTimer = setTimeout(async () => {
    if (refreshInFlight || pending || result?.recommendations[0] !== meal || byId("plan").hidden || document.hidden) return;
    refreshInFlight = true;
    const snapshot = result;
    try {
      const scope = {method:"POST", headers:{"Content-Type":"application/json"}};
      const url = "/api/v1/recipes/" + encodeURIComponent(meal.id) + "/compare?source=" + encodeURIComponent(state.recipeSource);
      const updated = await fetch(url, {...scope, body:JSON.stringify(priceScope(state.storeIds))});
      if (!updated.ok) throw new Error();
      const quote = await updated.json();
      checkedPrices.set(key, Date.now() + (quote.errors?.length ? 60_000 : 900_000));
      if (pending || result !== snapshot || byId("plan").hidden || byId("details").open) return;
      const response = await fetch("/api/v1/plans/recommendations", {...scope, body:JSON.stringify(planPayload(state))});
      if (response.ok && !pending && result === snapshot && !byId("details").open) {
        const refreshed = await response.json();
        if (pending || result !== snapshot || byId("details").open) return;
        if (state.recipeId) {
          const index = refreshed.recommendations.findIndex(item => item.id === state.recipeId);
          if (index > 0) refreshed.recommendations.unshift(...refreshed.recommendations.splice(index, 1));
        }
        result = refreshed;
        render(result, state);
      }
    } catch {
      checkedPrices.set(key, Date.now() + 60_000);
    } finally {
      refreshInFlight = false;
      schedulePriceRefresh();
    }
  }, 1800);
}
document.addEventListener("visibilitychange", schedulePriceRefresh);

function renderDetails(meal) {
  byId("ingredients").replaceChildren(...(meal.ingredients || []).map(ingredientRow));
  const totals = Object.entries(meal.store_totals || {});
  byId("store-totals").hidden = totals.length === 0;
  byId("store-totals").replaceChildren(...totals.map(([retailer, total]) => element(
    "li", storeName(retailer) + " · " + (meal.store_purchase_totals[retailer] === null ? "не все ингредиенты найдены"
      : "закупка " + price(meal.store_purchase_totals[retailer]) + (total == null ? "" : " · расход " + price(total)))
  )));
  byId("instructions").replaceChildren(...(meal.instruction_steps || []).map(step => element("li", step)));
  byId("instructions-note").hidden = Boolean(meal.instruction_steps?.length);
  const original = meal.original_instruction_steps || [];
  byId("original-steps").hidden = !original.length || meal.translation_status === "original";
  byId("original-steps").open = false;
  byId("original-instructions").replaceChildren(...original.map(step => element("li", step)));
  byId("recipe-source").hidden = !meal.url;
  if (meal.url) byId("recipe-source").href = meal.url;
}

function planPayload(next) {
  return {budget: next.budget, period: next.period, mode: next.mode, ...priceScope(next.storeIds),
    pantry: next.pantry, recipe_source: next.recipeSource, cursor: next.cursor, seen: next.seen,
    saved_prices: true, compact: true, ...currentSelection(next)};
}

byId("details").addEventListener("toggle", async () => {
  const meal = result?.recommendations[0];
  if (!byId("details").open || !meal || meal.ingredients || state.mode !== "catalog") return;
  byId("detail-status").textContent = "Загружаем состав и шаги…";
  try {
    const response = await fetch("/api/v1/plans/recommendations", {method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({...planPayload(state), compact:false, recipe_ids:[meal.id]})});
    if (!response.ok) throw new Error();
    const full = (await response.json()).recommendations.find(item => item.id === meal.id);
    if (result?.recommendations[0] !== meal) return;
    Object.assign(meal, full);
    renderDetails(meal);
    byId("detail-status").textContent = "";
  } catch {
    if (result?.recommendations[0] === meal) byId("detail-status").textContent = "Не удалось загрузить рецепт. Закройте и откройте состав ещё раз.";
  }
});

async function load(next, announcement = "", preview = null) {
  if (pending) return;
  if (preview) render(preview, next);
  setBusy(true);
  byId("network-note").textContent = "Считаем стоимость блюд…";
  try {
    const response = await fetch("/api/v1/plans/recommendations", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(planPayload(next))
    });
    if (!response.ok) throw new Error("HTTP " + response.status);
    const updated = await response.json();
    if (next.recipeId) {
      const index = updated.recommendations.findIndex(meal => meal.id === next.recipeId);
      if (index > 0) updated.recommendations.unshift(...updated.recommendations.splice(index, 1));
    }
    await account.save(next);
    state = next;
    result = updated;
    render(result, state);
    byId("announcement").textContent = announcement;
  } catch (err) {
    if (preview) render(result, state);
    byId("network-note").textContent = "Не удалось обновить план. " + err.message;
  } finally {
    setBusy(false);
  }
}

async function decide(action, id = result?.recommendations[0]?.id) {
  if (pending || !result || (!id && !["restore", "clear"].includes(action))) return;
  if (action === "accept" && result.recommendations[0]?.over_budget) return;
  const selection = currentSelection();
  if (action === "accept") selection.accepted.push(id);
  if (action === "skip") selection.skipped = [...selection.skipped, id].slice(-100);
  if (action === "remove") selection.accepted = selection.accepted.filter(key => key !== id);
  if (action === "clear") selection.accepted = [];
  if (action === "restore") selection.skipped = [];
  const preview = action === "skip"
    ? { ...result, recommendations: result.recommendations.filter(meal => meal.id !== id) }
    : null;
  const messages = {
    accept: "Блюдо добавлено в план.", skip: "Блюдо пропущено.",
    clear: "Корзина очищена.",
    remove: "Блюдо убрано из плана.", restore: "Пропущенные блюда возвращены."
  };
  const restart = action === "restore" || action === "clear";
  const next = {
    ...state,
    recipeId: null,
    seen: restart ? [] : state.seen,
    cursor: restart ? null : (
      ["accept", "skip"].includes(action) && result.recommendations.length === 1 && result.next_cursor
        ? result.next_cursor : state.cursor
    ),
    selections: { ...state.selections, [selectionKey(state)]: selection }
  };
  if (preview && !result.next_cursor) {
    setBusy(true);
    try { await account.save(next); } catch (err) {
      byId("network-note").textContent = err.message;
      return;
    } finally { setBusy(false); }
    state = next;
    result = preview;
    render(result, state);
    byId("announcement").textContent = messages[action];
    return;
  }
  return load(next, messages[action], preview);
}

byId("budget").value = state.budget;
form.elements.period.value = state.period;
byId("mode").value = state.mode;
const phoneLayout = matchMedia("(max-width: 680px)");
function navigate() {
  const section = { "#pantry": "pantry", "#pantry-heading": "pantry", "#stores": "stores", "#cart":"cart", "#account":"account" }[location.hash] || "plan";
  const basket = document.querySelector("aside.plan");
  const parent = section === "cart" || phoneLayout.matches ? byId("cart-host") : document.querySelector(".layout");
  if (basket.parentElement !== parent) parent.append(basket);
  for (const view of document.querySelectorAll("[data-view]")) view.hidden = view.id !== section;
  for (const link of document.querySelectorAll(".views a")) {
    if (link.hash === "#" + section) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  schedulePriceRefresh();
}
window.addEventListener("hashchange", navigate);
phoneLayout.addEventListener("change", navigate);
byId("budget-toggle").onclick = () => {
  const open = document.querySelector(".settings").classList.toggle("expanded");
  byId("budget-toggle").setAttribute("aria-expanded", String(open));
};
navigate();

async function saveStores() {
  const next = { ...state, storeIds: readStoreIds(), storeLabels: readStoreLabels(), seen: [], cursor: null };
  await load(next);
  byId("branch-status").textContent = state === next ? "Филиалы сохранены." : "Не удалось сохранить филиалы.";
}
byId("save-stores").addEventListener("click", saveStores);

function applySettings() {
  return load({
    ...state, budget: byId("budget").valueAsNumber, period: form.elements.period.value,
    mode: byId("mode").value, storeIds: readStoreIds(), storeLabels: readStoreLabels(),
    recipeId: null, cursor: null, seen: []
  });
}
form.addEventListener("submit", event => {
  event.preventDefault();
  applySettings();
});

byId("clear-cart").addEventListener("click", () => decide("clear"));
byId("accept").addEventListener("click", () => decide("accept"));
byId("skip").addEventListener("click", () => decide("skip"));
byId("restore").addEventListener("click", () => decide("restore"));
byId("next-recipes").addEventListener("click", () => {
  if (result?.next_cursor) {
    const page = result.recommendations.map(meal => meal.id);
    const seen = [...new Set([...state.seen, ...page])].slice(-100);
    load({ ...state, cursor: result.next_cursor, recipeId: null, seen });
  }
});
document.addEventListener("recipe-picked", event => {
  if (pending) return;
  const { id: recipeId, source: recipeSource } = event.detail;
  const next = {
    ...state, mode: "catalog", recipeId, recipeSource, cursor: null, seen: [],
    storeIds: readStoreIds(), storeLabels: readStoreLabels()
  };
  const selection = currentSelection(next);
  selection.skipped = selection.skipped.filter(key => key !== recipeId);
  next.selections = { ...state.selections, [selectionKey(next)]: selection };
  byId("mode").value = "catalog";
  location.hash = "plan";
  byId("library").close();
  load(next);
});

const photo = byId("photo");
const card = byId("card");
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
function resetGesture() {
  gesture = null;
  card.classList.remove("dragging");
  card.style.removeProperty("transform");
  delete photo.dataset.intent;
}

photo.addEventListener("pointerdown", event => {
  if (!event.isPrimary || event.button !== 0 || pending) return;
  gesture = { x: event.clientX, y: event.clientY, id: event.pointerId };
  card.classList.add("dragging");
  photo.setPointerCapture(event.pointerId);
});
photo.addEventListener("pointermove", event => {
  if (!gesture || gesture.id !== event.pointerId) return;
  const distance = Math.max(-100, Math.min(100, event.clientX - gesture.x));
  if (Math.abs(distance) > 18 && !reduceMotion.matches) {
    card.style.transform = "translateX(" + distance * .28 + "px) rotate(" + distance * .018 + "deg)";
  }
  photo.dataset.intent = Math.abs(distance) >= 42 ? (distance > 0 ? "accept" : "skip") : "";
});
photo.addEventListener("pointercancel", resetGesture);
photo.addEventListener("lostpointercapture", resetGesture);
photo.addEventListener("pointerup", event => {
  if (!gesture || gesture.id !== event.pointerId) return;
  const distance = event.clientX - gesture.x;
  const vertical = Math.abs(event.clientY - gesture.y);
  resetGesture();
  if (Math.abs(distance) >= 60 && Math.abs(distance) > vertical * 1.35) decide(distance > 0 ? "accept" : "skip");
});
document.addEventListener("keydown", event => {
  if (byId("plan").hidden || byId("library").open || event.defaultPrevented || event.repeat || event.altKey || event.ctrlKey || event.metaKey ||
      event.target.closest("input, select, button, a, summary") || !result?.recommendations.length) return;
  if (event.key === "ArrowLeft") decide("skip");
  if (event.key === "ArrowRight") decide("accept");
});
async function start() {
  setBusy(true);
  try {
    state = await account.open();
    account.baseline(state);
    byId("budget").value = state.budget;
    form.elements.period.value = state.period;
    byId("mode").value = state.mode;
    account.summary(state);
    renderPantry(state.pantry);
  } catch {
    byId("network-note").textContent = byId("account-message").textContent = "Не удалось загрузить данные. Обновите страницу.";
    return;
  }
  try {
    const response = await fetch("/api/v1/retailers", { signal: AbortSignal.timeout(5000) });
    if (!response.ok) throw new Error("HTTP " + response.status);
    const { items } = await response.json();
    retailers = new Map(items.map(item => [item.id, item]));
    const scoped = items.filter(item => item.pricing_enabled && item.requires_store);
    byId("retailer-fields").replaceChildren(...scoped.map(item => {
      const field = element("div");
      field.className = "store-field";
      const label = element("label", item.name + " · ID магазина");
      const select = element("select");
      select.id = "nearby-" + item.id;
      select.hidden = true;
      const input = element("input");
      input.id = "store-" + item.id;
      input.dataset.retailer = item.id;
      input.maxLength = 40;
      input.setAttribute("aria-label", item.name + " · ID магазина");
      input.value = (state.storeIds === null ? item.default_store_id : state.storeIds[item.id]) || "";
      label.htmlFor = input.id;
      const stored = state.storeLabels?.[item.id];
      const hint = element("small", stored?.id === input.value ? stored.address
        : input.value === item.default_store_id ? item.default_store_label || "" : "");
      field.append(label, select, input, hint);
      return field;
    }));
    byId("save-stores").hidden = !scoped.length;
  } catch (_) {
    // Existing store selections can still be sent when metadata is temporarily unavailable.
  }
  setBusy(false);
  load({ ...state, storeIds: readStoreIds() });
}

loadPantryProducts();
start();
