# seo-geo

Скилл для SEO и GEO: продвижение сайтов в Google, Яндексе и в ответах нейросетей (ChatGPT, Perplexity, Gemini, Алиса AI).

## Что умеет

- **Аудит сайта**: три оценки готовности (Google, Яндекс, GEO) и список находок по приоритетам P0–P3.
- **Выбор рынка**: зарубежье, СНГ или микс. По умолчанию определяется по самому сайту.
- **Правки в коде**: мета-теги, canonical, robots.txt, sitemap, hreflang, JSON-LD, llms.txt.
- **Семантика и контент**: запросы на позициях 5–20, подсказки, кластеры, брифы.
- **Ссылки, карты и справочники, мониторинг**: планы и проверки.

Накрутка поведенческих факторов и отзывов не поддерживается.

## Установка

```bash
git clone https://github.com/qqwm1ka/seo-geo.git ~/.claude/skills/seo-geo
```

Для Codex папка другая: `~/.codex/skills/seo-geo`.

## Скрипты отдельно

Нужен только Python 3, сторонних библиотек нет.

```bash
python3 -I scripts/robots_check.py https://example.com
python3 -I scripts/crawl_audit.py https://example.com --max-pages 20 --out audit-data.json
python3 -I scripts/score.py --audit audit-data.json --market auto --out report.md
python3 -I scripts/launch_check.py https://example.com --site client   # чек-лист подключения к Google, Яндексу и аналитике
```

Скрипты по умолчанию только читают. Отправка в IndexNow, на переобход и в Bing работает лишь с флагом `--send`.

## Доступы

Все необязательны, берутся из переменных окружения: `PSI_API_KEY`, `GSC_ACCESS_TOKEN`, `YANDEX_WEBMASTER_TOKEN`, `BING_WEBMASTER_KEY`. Как получить бесплатно: [references/apis.md](references/apis.md). Ключи в репозиторий не класть.

## Структура

| Папка | Что внутри |
|---|---|
| `SKILL.md` | режимы работы и правила |
| `references/` | справочники по Google, Яндексу, GEO, рынкам, ссылкам |
| `scripts/` | аудит, оценка, чек-лист подключения, работа с API |
| `assets/` | шаблоны отчёта, robots.txt и JSON-LD |
| `evals/` | тестовые сценарии и три учебных сайта, один из них на китайском |
