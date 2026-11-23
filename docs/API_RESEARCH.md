# Источники каталога и рецептов

Проверка выполнена 20 ноября 2026 года. Запросы ограничены отдельными поисками и карточками. Статус живого запроса относится к проверенной комбинации метода, параметров и магазина.

## ВкусВилл

Официальный MCP Streamable HTTP доступен по `https://mcp.vkusvill.ru/mcp`. Публичные инструменты доступны без OAuth. Актуальный каталог по адресу и персональные данные требуют регистрации OAuth-клиента и пользовательской авторизации OAuth 2.0 Authorization Code + PKCE S256. Условия описывают работу сторонних сервисов с личным кабинетом. Адаптер MVP использует публичный каталог и не принимает токены. Для будущего адресного режима официальный CLI демонстрирует обнаружение сервера авторизации, вход и обновление токенов. [MCP](https://mcp.vkusvill.ru/) · [Манифест](https://github.com/vkustech/vkusvill-mcp-server-manifest) · [Условия](https://vkusvill.ru/legal/usloviya-podklyucheniya-ii-agentov/) · [Регистрация](https://vkusvill.ru/oauth/registration/) · [CLI](https://github.com/vkustech/vkusvill-cli)

**Живой запрос.** `initialize` согласовал версию `2025-03-26`, `tools/list` вернул схемы. Поиск с `q`, `limit`, `mode=full`, `vvonly=0` вернул `data.items`. Карточка по `id` вернула объект `data`. Для товара проверены `id`, `name`, `weight.value/unit`, `unit`, `price.current/old/currency/discount_info`, `properties`, фото и URL. Состав и КБЖУ находятся в `properties`. Разные профили поставщиков не усредняются. `vkusvill_shops` вернул первую страницу магазинов, `vkusvill_products_discount` — акционные товары, включая пометку цены по карте. `vkusvill_product_barcode` принимает EAN-13, проверочный код вернул ответ «Товар по штрих-коду не найден». `vkusvill_recipes` вернул название, порции, фото, этапы, КБЖУ на 100 г, текст мер и связанные SKU ингредиентов.

**Реализация.** Поиск, карточки, GTIN, цены, публичные акции и первая страница магазинов. Адаптер валидирует аргументы по живому `tools/list`. Цена публичного каталога хранится с каналом `catalog`, без города, магазина и утверждения о наличии. Магазинный контекст поиска публичными инструментами не подтверждён. При оценке рецептов адаптер используется для поиска ингредиентов.

## Лента

Официальный Integration API, JSON без ключа и cookies, витрина `retailBrand=lo`. В официальном описании также указан отдельный MCP и параметры `stores`, `channel`, `limit`, `offset`, `query` и `categoryId`. Сторонний проект полезен для сверки полей, использует тот же официальный Integration API. [Спецификация Ленты](https://lenta.com/llms.txt) · [Исходники lenta-mcp](https://github.com/shndo1337/lenta-mcp) · [Исторический обзор внутренних интерфейсов](https://axiiom.ru/docs/store-apis-research/)

**Живой запрос.** `GET /v1/stores`, `GET /v1/stores/nearest/hub` и `GET /catalog/v1/categories` вернули JSON. `GET /catalog/v1/items` вернул товары для доставки `lo` и самовывоза `locc`, в частности по хабу `525`. В ответе доступны `id`, имя, фото, фасовка, `count`, `storeId`, цены и признак цены по карте. Цены в копейках. Карточка `GET /catalog/v1/items/345114` для `525` и `lo` подтвердила эту схему. Метод с каналом `cc` для проверенных хабов вернул HTTP 500, а `locc` ответил. В проверенных карточках GTIN и КБЖУ отсутствовали.

**Реализация.** Поиск и карточка по ID с контекстом магазина и канала, предложения, список магазинов и ближайшие хабы. `pickup` соответствует `locc`, `delivery` — `lo`. Публичный поиск по GTIN не подтверждён. Исторические маршруты `/api-gateway/v1/…` не используются.

## Магнит

**Живой запрос.** Без ключа и авторизации проверены поиск `POST /webgate/v2/goods/search` и карточка `GET /webgate/v2/goods/{id}/stores/{code}` с фактическими кодами московских магазинов. Проверка сверяет `storeCode` в ответе с выбранным филиалом. Каталог отдаёт SKU, цену в копейках, количество, сведения о развесе и условие цены по карте. В проверенной карточке молока доступны состав и КБЖУ на 100 г. Сайт публикует также JSON-LD. В нескольких проверках HTML с указанием филиала по умолчанию отдавал данные другого магазина. [Каталог Магнита](https://magnit.ru/catalog) · [Карта магазинов](https://magnit.ru/shops)

**Реализация.** Поиск, карточка, цены филиала и КБЖУ по данным карточки. Для развесного товара используется явная цена за килограмм. Цена, доступная только по карте, сохраняется с признаком лояльности. Ближайшие филиалы берутся из данных карты Магнита. Торговые точки сортируются по расстоянию по прямой. Проверенные маршруты обслуживают веб-витрину и могут меняться. API продавцов Магнит Маркета — отдельный продукт. [API Магнит Маркета](https://github.com/magnit-tech/market-partner-api)

## Пятёрочка

Неофициальные клиенты описывают поиск магазина и SAP-код, геолокацию, каталог и режим покупки через `5d.5ka.ru/api` и `api.5ka.ru/api`. Встречаются браузерная сессия и защитные требования. Доступ для агрегатора, GTIN, КБЖУ и стабильный формат магазинной цены не подтверждены живым запросом. **Реализация.** Адаптер `unavailable`. [Клиент](https://github.com/Open-Inflation/pyaterochka_api) · [Документация клиента](https://open-inflation.github.io/pyaterochka_api/) · [Сторонние MCP](https://github.com/dreamcatchered/pyaterochka-mcp-tool) · [Исследовательский MCP](https://github.com/shi-kirill/pyaterochka-mcp)

## Дикси, Самокат и Перекрёсток

| Сеть | Что описано сторонними авторами | Подключение |
| --- | --- | --- |
| Дикси | Витрина и карточки с HTML и структурированными данными, цены и акции по магазину. Автоматический доступ ограничен. GTIN и КБЖУ как стабильные поля не подтверждены. | `unavailable` |
| Самокат | Ассортимент и цена по адресу доставки, сведения витрины. Публичный документированный программный доступ не подтверждён. | `unavailable` |
| Перекрёсток | Данные карточек и цен веб-витрины, контекст региона. У сторонних клиентов есть сообщения о защите. Стабильный доступ к остаткам, GTIN и КБЖУ не подтверждён. | `unavailable` |

Живые запросы защищённых каталогов не выполнялись. Для интеграции нужен опубликованный API или соглашение на получение каталога. [Парсеры сетей](https://github.com/BZKDP/retail-price-parsers) · [Site_parser](https://github.com/markincoder/Site_parser) · [market_parser](https://github.com/vakudo/market_parser)

## Едадил

Официальные инструкции описывают входящую передачу предложений, цен и штрихкодов от партнёров. Поиск, чтение скидок и магазинных данных через публичный API не подтверждены. **Реализация.** Экспериментальный адаптер `unavailable`. [Товары и штрихкоды](https://yandex.ru/support/edadeal-partner/ru/json-barcodes) · [Предложения со штрихкодами](https://yandex.ru/support/edadeal-partner/ru/json-offers-barcodes)

## Купер

Client apps API заявляет каталоги для клиентских приложений. В розничной витрине есть Дикси, Магнит, Пятёрочка, Перекрёсток и другие сети. Успешное чтение товаров с ценами через открытый API без выданного доступа не подтверждено. В документации указан адрес для подключения `new.partners@sbermarket.ru`. [Документация](https://docs.kuper.ru/) · [Розничная витрина](https://kuper.ru/)

## Open Food Facts

Официальный открытый источник товарных данных. Read API не требует ключа. Требуется идентифицирующий User-Agent с контактным адресом. Документация устанавливает 15 запросов в минуту для карточек и 10 для поиска с одного IP. Приложение использует интервалы 4,1 и 6,1 секунды соответственно. КБЖУ и граммовка могут быть неполными. Розничная цена, доступность товара и контекст магазина в этом адаптере отсутствуют. [Документация](https://openfoodfacts.github.io/documentation/docs/Product-Opener/api/) · [Условия данных и изображений](https://world.openfoodfacts.org/terms-of-use)

**Живой запрос.** `GET /api/v3/product/3017620422003` вернул Nutella, GTIN, название и `nutriments`. В `/api/v2/search` текстовый `search_terms` не фильтрует выдачу. Legacy-поиск `/cgi/search.pl` не ответил за 8 секунд. `https://search.openfoodfacts.org/search?q=nutella&page_size=1` вернул подходящую карточку в `hits`.

**Реализация.** v3 для карточки по GTIN и Search-a-licious для полнотекстового поиска. Запрос с кириллицей использует язык `ru`, который проверен поиском «молоко». Сохраняются доступные бренд, фасовка, состав, фото, компоненты КБЖУ и их источник. Расчёт из `100g` или `100ml` возможен при совпадении измерения.

## X5 Dialog Analytics

Официальный коммерческий аналитический источник. Через справочник можно получить EAN, бренд, массу нетто и другие признаки с ключом `x5-api-key`. Публичные розничные цены и остатки этим контрактом не подтверждены. Запросы с ключом не выполнялись. [Справочник X5](https://analytics.dialog.x5.ru/docs/preparing-reports/get-goods-file/)

## TheMealDB

Единый источник рецептов для планировщика. Ключ `1` предоставляется для разработки и обучения. Условия публичной публикации описаны поставщиком. Живыми запросами проверены поиск `search.php?s=…` и загрузка `lookup.php?i=…` для блинчиков (52854) и омлета с хлебом (53076). Адаптер нормализует `meals`, `strIngredient1…20`, `strMeasure1…20`, фото и шаги. Товары и цены для ингредиентов приложение ищет отдельно в розничных каталогах. [Документация TheMealDB](https://www.themealdb.com/api.php)

## Изображение прототипа

Файл [meals.png](../app/web/meals.png) создан встроенным imagegen. Четыре фотографии в сетке используются как иллюстрации локальных карточек. Промпт генерации:

> Use case: photorealistic-natural. One square editorial food contact sheet in an exact borderless 2 by 2 grid, each quarter fully independent, for a meal planning application's prototype. Each dish takes center stage in its own quadrant, overhead camera with slight angle, contemporary Russian home kitchen daylight and vivid true-to-life texture. Top left: chicken, buckwheat groats and carrots on an ivory plate on olive fabric. Top right: oatmeal, banana slices and blueberries in a light bowl on a peach cloth. Bottom left: golden pasta with red tomatoes, white beans and parsley in a green plate. Bottom right: rustic potato, chickpea and carrot stew in a shallow blue bowl. Frame each as its own centered food photograph with some space around the plate; quadrant boundaries at the exact center of the full image. No borders, no labels, no letters, no people, no watermark.
