(() => {
  "use strict";

  const get = id => document.getElementById(id);
  const dialog = get("library");
  const results = get("library-results");
  const detail = get("library-recipe");
  const status = get("library-status");
  const more = get("library-more");
  const currency = new Intl.NumberFormat("ru-RU", { style: "currency", currency: "RUB" });
  const amount = new Intl.NumberFormat("ru-RU", { maximumFractionDigits: 1 });
  const categoryLabels = {
    Breakfast: "Завтраки", Beef: "Говядина", Chicken: "Курица", Dessert: "Десерты",
    Goat: "Козлятина", Lamb: "Баранина", Miscellaneous: "Разное", Pasta: "Паста",
    Pork: "Свинина", Seafood: "Рыба и морепродукты", Side: "Гарниры", Starter: "Закуски",
    Vegan: "Веганские", Vegetarian: "Вегетарианские",
  };
  let offset = 0;
  let listing;
  let details;

  function node(tag, content) {
    const element = document.createElement(tag);
    if (content !== undefined) element.textContent = content;
    return element;
  }

  async function read(path, init = {}) {
    const response = await fetch("/api/v1/recipes" + path, init);
    if (!response.ok) throw new Error("Request failed");
    return response.json();
  }

  function listItem(recipe) {
    const button = node("button");
    button.type = "button";
    button.className = "library-result";
    if (recipe.image_url) {
      button.append(photo(recipe, "", true));
    }
    button.append(node("span", recipe.name));
    button.addEventListener("click", () => showRecipe(recipe.id, recipe.source));
    return button;
  }

  function photo(recipe, alt, lazy = false) {
    const image = node("img");
    image.alt = alt;
    if (lazy) image.loading = "lazy";
    let backup = recipe.original_image_url;
    image.onerror = () => {
      if (backup && backup !== image.src) {
        image.src = backup;
        backup = null;
      } else {
        image.hidden = true;
      }
    };
    image.src = recipe.image_url;
    return image;
  }

  async function browse(reset = false) {
    listing?.abort();
    details?.abort();
    const controller = new AbortController();
    listing = controller;
    if (reset) {
      offset = 0;
      results.replaceChildren();
    }
    detail.hidden = true;
    status.textContent = "Загружаем рецепты…";
    more.hidden = true;
    const params = new URLSearchParams({ offset, source: get("library-source").value });
    if (get("library-category").value) params.set("category", get("library-category").value);
    const query = get("library-q").value.trim();
    if (query) params.set("q", query);
    try {
      const data = await read("/library?" + params, { signal: controller.signal });
      results.append(...data.items.map(listItem));
      offset = data.offset + data.limit;
      more.hidden = !data.has_more;
      status.textContent = results.childElementCount ? "" : "Рецепты по этому запросу не найдены.";
    } catch (error) {
      if (error.name !== "AbortError") status.textContent = "Каталог временно недоступен. Попробуйте ещё раз.";
    }
  }

  let importCursor;
  const importButton = get("import-recipes");
  importButton.addEventListener("click", async () => {
    importButton.disabled = true;
    get("import-note").textContent = "Сохраняем рецепты и фотографии…";
    try {
      const data = await read("/import?" + new URLSearchParams({source: get("library-source").value, cursor: importCursor}), {method: "POST"});
      await categories();
      get("import-note").textContent = "Добавлено рецептов: " + data.added;
    } catch {
      get("import-note").textContent = "Не удалось загрузить рецепты. Попробуйте ещё раз.";
    } finally {
      importButton.disabled = false;
    }
  });

  async function categories() {
    try {
      const current = get("library-category").value;
      const source = get("library-source").value;
      importButton.disabled = true;
      importCursor = (await read("/import-status?" + new URLSearchParams({source}))).cursor;
      importButton.hidden = importCursor === null;
      importButton.disabled = false;
      const data = await read("/categories?" + new URLSearchParams({ source }));
      const all = node("option", "Все категории");
      all.value = "";
      get("library-category").replaceChildren(all, ...data.items.map(item => {
        const option = node("option", source === "themealdb" ? categoryLabels[item.id] || item.name : item.name);
        option.value = item.id;
        return option;
      }));
      const preferred = data.items.find(item => item.id === current);
      if (preferred) get("library-category").value = preferred.id;
      await browse(true);
    } catch (_) {
      status.textContent = "Категории библиотеки временно недоступны.";
    }
  }

  function button(label, handler, className = "secondary") {
    const result = node("button", label);
    result.type = "button";
    result.className = className;
    result.addEventListener("click", handler);
    return result;
  }

  function render(recipe) {
    const title = node("h3", recipe.name);
    title.tabIndex = -1;
    const ingredients = node("ul");
    ingredients.className = "ingredient-list";
    ingredients.append(...recipe.ingredients.map(item => node("li", [item.name, item.quantity].filter(Boolean).join(" · "))));
    const steps = node("ol");
    steps.className = "recipe-steps";
    steps.append(...recipe.instruction_steps.map(part => node("li", part)));
    const compare = button("Сравнить цены", () => loadPrices(recipe.id, recipe.source, pricing, compare, ingredients), "primary");
    const pricing = node("p");
    pricing.setAttribute("role", "status");
    detail.replaceChildren(title);
    if (recipe.image_url) {
      detail.append(photo(recipe, recipe.name));
    }
    detail.append(node("h4", "Ингредиенты"), ingredients, node("h4", "Приготовление"), steps.childElementCount ? steps : node("p", "Источник не указал шаги приготовления."));
    if (recipe.original_instruction_steps?.length && recipe.translation_status !== "original") {
      const originals = node("details");
      const list = node("ol");
      list.append(...recipe.original_instruction_steps.map(part => node("li", part)));
      originals.append(node("summary", "Шаги в оригинале"), list);
      detail.append(originals);
    }
    detail.append(compare, pricing);
    if (recipe.url) {
      const source = node("a", "Оригинал рецепта");
      source.href = recipe.url;
      source.className = "recipe-source";
      detail.append(source);
    }
    detail.hidden = false;
    title.focus({ preventScroll: true });
    detail.scrollIntoView({ block: "start" });
  }

  async function showRecipe(id, source) {
    details?.abort();
    const controller = new AbortController();
    details = controller;
    status.textContent = "Загружаем рецепт…";
    detail.hidden = true;
    try {
      const recipe = await read("/" + encodeURIComponent(id) + "?" + new URLSearchParams({ source }), { signal: controller.signal });
      render(recipe);
      status.textContent = "";
    } catch (error) {
      if (error.name !== "AbortError") status.textContent = "Рецепт не загрузился.";
    }
  }

  async function loadPrices(id, source, pricing, compare, ingredients) {
    compare.disabled = true;
    pricing.textContent = "Проверяем цены ингредиентов…";
    try {
      const quote = await read("/" + encodeURIComponent(id) + "/compare?" + new URLSearchParams({ source }), {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ ...priceScope(readStoreIds()), pantry: state.pantry }),
      });
      ingredients.replaceChildren(...quote.ingredients.map(ingredientRow));
      const nutrients = { kcal: "ккал", protein: "белки, г", fat: "жиры, г", carbs: "углеводы, г" };
      const values = Object.entries(nutrients).flatMap(([key, label]) => {
        const value = quote.nutrition?.[key] ?? quote.partial_nutrition?.[key];
        return value == null ? [] : [label + " " + amount.format(value)];
      });
      const nutrition = " " + nutritionCaption(quote) + (values.length ? " " + values.join(" · ") + "." : "");
      if (quote.purchase_cost == null) {
        const missing = quote.ingredients.filter(row => row.included && row.reason).map(row => row.name);
        pricing.textContent = "Полная оценка недоступна." + (missing.length ? " Не хватает данных — " + missing.join(", ") + "." : "")
          + nutrition;
        return;
      }
      pricing.textContent = "Закупка " + currency.format(quote.purchase_cost)
        + (quote.used_cost == null ? " · полный расход неизвестен" : " · расход " + currency.format(quote.used_cost))
        + (quote.analysis_status === "pending" ? " · ингредиенты в очереди на разбор ИИ" : "")
        + (quote.price_estimated ? " · есть ориентировочные цены" : "")
        + (quote.partial_price ? " · часть ингредиентов учтена по 0 ₽" : "")
        + (quote.stale ? " · в расчёте есть старые цены." : ".") + nutrition;
      pricing.append(" ", button("Показать в подборке", () => {
        document.dispatchEvent(new CustomEvent("recipe-picked", { detail: { id, source } }));
      }));
    } catch (_) {
      pricing.textContent = "Цены не загрузились.";
    } finally {
      compare.disabled = false;
    }
  }

  get("open-library").addEventListener("click", async () => {
    dialog.showModal();
    status.textContent = "Загружаем каталог…";
    try {
      const selected = get("library-source").value;
      const data = await read("/sources");
      if (!dialog.open) return;
      get("library-source").replaceChildren(...data.items.map(item => {
        const option = node("option", item.name);
        option.value = item.id;
        return option;
      }));
      get("library-source").value = selected || data.default;
      get("library-source-field").hidden = data.items.length < 2;
      await categories();
    } catch (_) {
      status.textContent = "Каталог временно недоступен.";
    }
  });
  get("close-library").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => { listing?.abort(); details?.abort(); });
  get("library-form").addEventListener("submit", event => { event.preventDefault(); browse(true); });
  get("library-category").addEventListener("change", () => { get("library-q").value = ""; browse(true); });
  get("library-source").addEventListener("change", () => categories());
  more.addEventListener("click", () => browse());
})();
