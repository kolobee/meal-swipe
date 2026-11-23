"use strict";

function branchSelection(network) {
  const input = byId("store-" + network.retailer);
  if (!input) return;
  const field = input.closest(".store-field");
  const select = field.querySelector("select");
  const label = field.querySelector("label");
  const hint = field.querySelector("small");
  const options = network.items.map(store => {
    const address = store.address || "Филиал " + store.external_id;
    const meters = store.distance_m;
    const distance = meters < 1000 ? grams.format(meters) + " м" : grams.format(meters / 1000) + " км";
    const option = element("option", address + " · " + distance);
    option.value = store.external_id;
    option.dataset.address = address;
    return option;
  });
  const manual = element("option", "Ввести код вручную");
  manual.value = "";
  select.replaceChildren(...options, manual);
  select.hidden = options.length === 0;
  const apply = () => {
    input.value = select.value;
    input.hidden = Boolean(select.value);
    label.htmlFor = select.hidden ? input.id : select.id;
    label.textContent = network.name + (select.hidden ? " · ID магазина" : "");
    hint.textContent = select.value ? "" : "Можно ввести код филиала вручную.";
  };
  apply();
  select.onchange = () => {
    apply();
    if (input.hidden) saveStores();
    else input.focus();
  };
}

function deviceCoordinates() {
  return new Promise((resolve, reject) => navigator.geolocation.getCurrentPosition(
    position => resolve(position.coords), reject,
    { enableHighAccuracy: true, timeout: 20000, maximumAge: 0 }
  ));
}

function enteredCoordinates() {
  const parts = byId("coordinates").value.trim().match(/^([+-]?\d+(?:\.\d+)?)[,\s]+([+-]?\d+(?:\.\d+)?)$/);
  if (!parts || Math.abs(Number(parts[1])) > 90 || Math.abs(Number(parts[2])) > 180) {
    throw new Error("coordinates");
  }
  return { latitude: Number(parts[1]), longitude: Number(parts[2]) };
}

let placeRequest;
async function showPlace(latitude, longitude) {
  placeRequest?.abort();
  const controller = new AbortController();
  placeRequest = controller;
  const label = byId("point-name");
  label.textContent = "Определяем город и страну…";
  try {
    const response = await fetch("/api/v1/stores/place", {method: "POST", headers: {"Content-Type": "application/json"},
      signal: controller.signal, body: JSON.stringify({latitude, longitude})});
    if (!response.ok) throw new Error();
    const {city, country} = await response.json();
    if (!controller.signal.aborted) label.textContent = [city, country].filter(Boolean).join(", ") || "Название места не найдено";
  } catch {
    if (!controller.signal.aborted) label.textContent = "Название места временно недоступно";
  }
}

async function locateStores(readCoordinates) {
  if (pending || locating) return;
  const note = byId("location-note");
  locating = true;
  setBusy(false);
  note.textContent = "Запрашиваем местоположение…";
  try {
    const coords = await readCoordinates();
    const lat = coords.latitude.toFixed(5);
    const lon = coords.longitude.toFixed(5);
    byId("point-label").textContent = readCoordinates === deviceCoordinates ? "Определено устройством" : "Указано вручную";
    byId("point-value").textContent = lat + ", " + lon;
    byId("point-accuracy").textContent = Number.isFinite(coords.accuracy) ? "Точность около " + Math.ceil(coords.accuracy) + " м" : "";
    byId("point-map").href = "https://www.openstreetmap.org/?mlat=" + lat + "&mlon=" + lon + "#map=16/" + lat + "/" + lon;
    byId("point").hidden = false;
    showPlace(Number(coords.latitude.toFixed(3)), Number(coords.longitude.toFixed(3)));
    note.textContent = "Ищем магазины рядом…";
    const response = await fetch("/api/v1/stores/nearby", {
      method: "POST", headers: { "Content-Type": "application/json" }, signal: AbortSignal.timeout(28000),
      body: JSON.stringify({ latitude: Number(coords.latitude.toFixed(3)), longitude: Number(coords.longitude.toFixed(3)) })
    });
    if (!response.ok) throw new Error("HTTP " + response.status);
    const { retailers: nearby } = await response.json();
    if (!nearby.some(network => network.status.status === "available")) throw new Error("No retailer responded");
    nearby.filter(network => network.status.status === "available").forEach(branchSelection);
    const missing = nearby.filter(network => network.status.status === "available" && !network.items.length);
    const failed = nearby.filter(network => network.status.status !== "available");
    const updates = [];
    if (nearby.some(network => network.items.length)) updates.push("Выбраны ближайшие магазины. Можно сменить филиал.");
    if (missing.length) updates.push("Рядом нет магазинов сетей " + missing.map(network => network.name).join(", ") + ".");
    if (failed.length) updates.push("Не удалось проверить сети " + failed.map(network => network.name).join(", ") + ".");
    note.textContent = updates.join(" ");
    await saveStores();
  } catch (error) {
    note.textContent = error.message === "coordinates" ? "Введите широту и долготу, например 55.752, 37.619."
      : error.code === 1 ? "Доступ к местоположению закрыт. Можно ввести код филиала."
      : error.code === 2 || error.code === 3 ? "Не удалось определить местоположение. Можно ввести код филиала."
      : "Не удалось найти магазины. Попробуйте ещё раз или введите код филиала.";
  } finally {
    locating = false;
    setBusy(pending);
  }
}
byId("locate").addEventListener("click", () => {
  if (window.isSecureContext && navigator.geolocation) return locateStores(deviceCoordinates);
  byId("location-note").textContent = "Для GPS откройте приложение по HTTPS или на localhost. Здесь можно вставить координаты из карт.";
  const link = byId("https-location");
  const target = new URL(location.href);
  target.protocol = "https:";
  target.port = "8443";
  link.href = target.href;
  link.hidden = false;
  byId("manual-location").open = true;
  byId("coordinates").focus();
});
byId("search-coordinates").addEventListener("click", () => locateStores(enteredCoordinates));
