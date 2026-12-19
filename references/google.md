# Google: правила и техничка

Сверено с Google Search Central в 12.2026.

## Апдейты и политика

- Helpful content с 03.2024 встроен в core-алгоритм. Отдельного «фильтра» больше нет, качество оценивается постоянно.
- Core-апдейты 2025–2026: 03.2025, 06.2025, 12.2025, 03.2026, 05.2026, 11.2026. Spam-апдейты: 08.2025, 03/06/08/09.2026. История: https://status.search.google.com
- После падения в апдейт не правь сайт хаотично. Сравни в GSC страницы и запросы до и после, найди просевшие шаблоны и чини качество этих шаблонов.

### Spam policies, которые чаще всего задевают

- **Scaled content abuse**: массовые страницы ради ранжирования без ценности, неважно, люди их писали или генератор. Сюда же Google относит страницы под каждую вариацию fan-out-запроса AI.
- **Expired domain abuse**: покупка дропа с историей ради чужого авторитета под несвязанный контент.
- **Site reputation policy** (бывший parasite SEO): сторонний контент на авторитетном сайте ради его веса. С 30.08.2026 ручные меры по этой политике не действуют на выдачу в ЕЭЗ.
- Классика: клоакинг, дорвеи, скрытый текст, ссылочные схемы, накрученные отзывы, вредоносный код.

## E-E-A-T

Это не фактор, а то, на что смотрят асессоры. Сигналы на странице:
- **Experience**: личный опыт, свои фото, скриншоты, данные, кейсы.
- **Expertise**: автор с био и ссылкой на профиль (`Person` + `ProfilePage`).
- **Authoritativeness**: упоминания и ссылки с профильных сайтов, Википедия.
- **Trust** (главное): контакты, юрлицо, политика возврата, HTTPS, честные цены, даты публикации и обновления.

## Core Web Vitals

Оценка по 75-му перцентилю реальных пользователей (CrUX):

| Метрика | Хорошо | Плохо |
|---|---|---|
| LCP | ≤ 2.5 с | > 4.0 с |
| INP (заменил FID в 03.2024) | ≤ 200 мс | > 500 мс |
| CLS | ≤ 0.1 | > 0.25 |

CWV — слабый фактор-тайбрейкер, но плохой INP/LCP бьёт по конверсии и по Proficit в Яндексе. Что обычно чинить:
- LCP: hero-картинка в AVIF/WebP с `fetchpriority="high"`, без lazy на первом экране, preload шрифта, меньше блокирующего JS/CSS.
- INP: дробить длинные задачи, откладывать сторонние скрипты (аналитика, чаты, виджеты), `content-visibility`.
- CLS: `width`/`height` у картинок и iframe, резерв места под баннеры, `font-display: swap` с подогнанным fallback.

## Структурированные данные

- Формат JSON-LD. Шаблоны в `assets/schema/`. Разметка должна совпадать с видимым контентом.
- **Rich results сейчас дают:** Article, Breadcrumb, Product (+ Offer, Review snippet, merchant listings), Local business, Organization (логотип, sitelinks), Event, Job posting, Recipe, Video, Discussion forum, Q&A, Profile page, Software app, Dataset, Course list и другие из галереи.
- **Больше не дают:** FAQ (не показывается с 07.05.2026), HowTo. В 2025 убраны Claim Review, Course Info, Estimated Salary и ещё ряд типов. Разметку можно оставить, вреда нет.
- Для GEO разметка не «волшебная»: Google прямо говорит, что специальная разметка под AI не нужна. Но `Organization` с `sameAs`, `Person` и `Product` с ценой помогают движкам однозначно понять сущность.
- Проверка: Rich Results Test и validator.schema.org (только UI, API нет). Локально JSON-LD разбирает `crawl_audit.py`.

## Индексация и техничка

- Один канонический URL: `rel=canonical` на себя, 301 с http/www-вариантов, без цепочек редиректов.
- `noindex` для служебных страниц (поиск, фильтры без спроса, корзина, ЛК). Disallow только для экономии обхода, не для удаления из индекса.
- sitemap.xml: только канонические URL с кодом 200, `lastmod` по факту изменения.
- **JS-сайты**: важный контент и ссылки должны быть в исходном HTML (SSR/SSG/пререндер). Google рендерит JS с задержкой, AI-краулеры (GPTBot, ClaudeBot, PerplexityBot) JS почти не выполняют. Пустая оболочка `<div id="root">` — P0 для GEO.
- **hreflang** (понимают Google и Яндекс): взаимные ссылки между языковыми версиями + `x-default`, коды вида `ru`, `en`, `en-GB`. Ошибки невзаимности видно в `crawl_audit.py`.
- Мобильная версия равна десктопной по контенту (mobile-first indexing).
- Внутренние ссылки: каждая важная страница в 3 кликах от главной, анкоры описательные, хлебные крошки.

## Search Console: что смотреть

1. Индексирование → Страницы: причины «Просканировано, не проиндексировано» и «Обнаружено, не проиндексировано» указывают на качество или обход.
2. Эффективность: запросы на позициях 5–20 (`gsc.py --mode striking`), страницы с падением кликов.
3. **Generative AI performance** (с 06.2026): показы и клики из AI Overviews и AI Mode.
4. Настройки → **Search generative AI**: сайт должен быть включён, иначе в AI-функции он не попадёт.
5. Core Web Vitals, HTTPS, ручные меры, проблемы безопасности.
6. URL Inspection: до 2000 запросов в сутки на ресурс.

## Bing

Отдельно стоит потому, что ChatGPT search и Copilot опираются на индекс Bing. Добавь сайт в Bing Webmaster Tools (можно импортом из GSC) и отправляй URL через IndexNow. Отчёт **AI Performance** (с 02.2026) показывает цитирования в Copilot и AI-сводках Bing, без кликов.

## Источники

- Spam policies: https://developers.google.com/search/docs/essentials/spam-policies
- Галерея rich results: https://developers.google.com/search/docs/appearance/structured-data/search-gallery
- Упрощение выдачи 2025: https://developers.google.com/search/blog/2025/06/simplifying-search-results
- Site reputation 2026: https://developers.google.com/search/blog/2026/08/update-site-reputation-policy
- AI-гайд: https://developers.google.com/search/docs/fundamentals/ai-optimization-guide
- Лимиты GSC API: https://developers.google.com/webmaster-tools/limits
