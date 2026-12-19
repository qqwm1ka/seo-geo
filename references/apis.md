# Бесплатные API и доступы

Все токены передаются через переменные окружения. В файлы проекта, отчёты и чат их не пишем.

| Переменная | Для чего | Обязательна |
|---|---|---|
| `PSI_API_KEY` | PageSpeed Insights (без ключа работает, но с жёстким лимитом) | нет |
| `GSC_ACCESS_TOKEN` | Search Console API | для `gsc.py` |
| `YANDEX_WEBMASTER_TOKEN` | Яндекс Вебмастер API | для `yandex_webmaster.py` |
| `BING_WEBMASTER_KEY` | Bing Webmaster API | для `bing_webmaster.py` |

## PageSpeed Insights

- Ключ: Google Cloud Console → новый проект → включить «PageSpeed Insights API» → Credentials → API key. Бесплатно.
- `GET https://pagespeedonline.googleapis.com/pagespeedonline/v5/runPagespeed?url=…&strategy=mobile&category=performance&key=…`
- В ответе `lighthouseResult` (лаборатория) и `loadingExperience` (полевые CrUX для URL или origin). Полевых данных нет у сайтов с малым трафиком, это нормально.

## Search Console API

- Свой OAuth-токен без библиотек проще всего получить так:
  1. Google Cloud → включить «Google Search Console API» → OAuth client (Desktop).
  2. Взять токен в OAuth Playground (developers.google.com/oauthplayground), scope `https://www.googleapis.com/auth/webmasters.readonly`, указав свой client id и secret в настройках.
  3. `export GSC_ACCESS_TOKEN=ya29...`. Токен живёт около часа.
- Альтернатива для постоянной работы — сервисный аккаунт, добавленный в ресурс GSC как пользователь. Но для этого нужен JWT-подпись, а скрипты на stdlib её не делают. Для разовых аудитов хватает access token.
- Ресурс: `sc-domain:example.com` (доменный) или `https://example.com/` (URL-префикс).
- `searchanalytics.query`: до 25 000 строк за запрос, данные за 16 месяцев. URL Inspection — 2000 запросов в сутки на ресурс.

## Яндекс Вебмастер API v4.1

- Токен: oauth.yandex.ru → создать приложение → доступ «Яндекс.Вебмастер: получение информации и управление сайтами» → получить OAuth-токен для своего аккаунта (поток `response_type=token`).
- `export YANDEX_WEBMASTER_TOKEN=y0_...`, заголовок `Authorization: OAuth <token>`.
- База `https://api.webmaster.yandex.net/v4/`. Сначала `GET /user` → `user_id`, затем `/user/{user_id}/hosts`.
- Ресурсы, которые использует скрипт: `hosts`, `hosts/{host_id}/summary`, `sqi-history` (ИКС), `search-queries/popular`, `indexing/history`, `recrawl/quota`, `recrawl/queue` (POST, только с `--send`).
- `host_id` выглядит как `https:example.com:443`.

## IndexNow

- Ключ 8–128 символов `[a-zA-Z0-9-]`. Файл `https://site/{key}.txt` с текстом ключа в корне сайта.
- `POST https://yandex.com/indexnow` (или `https://api.indexnow.org/indexnow`, `https://www.bing.com/indexnow`), JSON `{"host","key","keyLocation","urlList"}`, до 10 000 URL.
- Ответы: 200/202 — принято; 400 — плохой запрос; 403 — ключ не найден; 422 — URL не с этого хоста; 429 — слишком часто.
- Отправлять только новые и изменённые URL, а не весь сайт каждый день.

## Bing Webmaster

- bing.com/webmasters → добавить сайт (быстрее импортом из GSC) → Settings → API access → API key. Ключ один на пользователя и подходит ко всем его сайтам.
- Важен не только ради Bing: на его индексе работают ChatGPT search и Copilot. Для международки и микса подключать обязательно.
- Скрипт `bing_webmaster.py`: `sites`, `queries` (с `--striking` — позиции 5–20), `pages`, `traffic`, `crawl`, `url`, `keyword` (частоты Bing по стране и языку), `submit` (только с `--send`).
- Эндпоинт `https://ssl.bing.com/webmaster/api.svc/json/<Метод>?apikey=…&siteUrl=…`, ответ в `{"d": …}`, даты вида `/Date(мс-0700)/` скрипт переводит в ISO.
- Запросы и страницы обновляются раз в неделю, трафик — по дням, статистика обхода — за 6 месяцев.
- `SubmitUrlBatch`: до 500 URL за раз и не больше дневной квоты (`quota`). Для обычной отправки проще IndexNow, он бесплатный и без квоты Bing.
- Отчёта «AI Performance» (цитирования в Copilot) в публичном API на момент проверки (12.2026) не было, только в кабинете.

## Wordstat

- Веб-интерфейс wordstat.yandex.ru — бесплатно, нужен вход в Яндекс. Пользователь выгружает сам, или смотришь в браузере, если он разрешил.
- API Wordstat в Yandex Cloud тарифицируется отдельно. По правилу «только бесплатное» скрипт для него не делаем. Если пользователь сам захочет подключить его, это отдельная задача.

## Подсказки (suggest.py)

- Google: `https://suggestqueries.google.com/complete/search?client=firefox&hl=ru&q=…`
- Яндекс: `https://suggest.yandex.ru/suggest-ff.cgi?part=…&uil=ru`
- Неофициальные эндпоинты: работают без ключа, но могут меняться. Скрипт делает паузу между запросами и не больше ~40 запросов за запуск.

## Чего нет в API

Rich Results Test, validator.schema.org, Яндекс «Проверка структурированных данных», ИКС чужих сайтов — только через веб-интерфейс. JSON-LD локально проверяет `crawl_audit.py` (синтаксис и типы), а соответствие правилам Google проверяет Rich Results Test.
