# Запуск исследований

Рабочая папка: `D:\PROJECT\Conversation  Assistant` (два пробела).
Python: `.venv\Scripts\python.exe`, jsonschema 4.26.0 уже установлен.
Новый checkout: Python 3.11+, `python -m pip install -r requirements-research.txt`.
Корневой .env остаётся только на машине; используется существующим GigaChatClient.
Публичный CA — по прежнему setup_gigachat_ca, запускается явно, не при импорте.

```powershell
& '.\.venv\Scripts\python.exe' -m unittest tests.test_nightly_research tests.test_gigachat tests.test_three_sections -q
& '.\.venv\Scripts\python.exe' -m backend.nightly_research run --output data/nightly/UNIQUE-smoke
& '.\.venv\Scripts\python.exe' -m backend.nightly_research run --output data/nightly/UNIQUE-live --live --max-calls 3 --max-tokens 60000 --max-seconds 300
```

`--direct` отключает только системный proxy для этого клиента. TLS остаётся включённым.
`--prompt FILE` выбирает кандидат, `--split validation` — проверочный набор.
`--iterations 1..10` повторяет ОДИН зафиксированный кандидат для оценки разброса;
исследовательские итерации с изменением гипотезы выполняет агент отдельными запусками.
Входы не усекать. Итерации по умолчанию 1. Все старые каталоги read-only; output
обязан быть новым. Одновременно работает только один runner (OS file lock).
После краша замок ОС освобождается. Сначала проверить pending attempt без response;
автоматический повтор такой генерации запрещён. При смене ревизии модели — остановка.
Передайте --expected-model-revision с ревизией предыдущего сравнимого запуска, чтобы проверить уже первый ответ каждого варианта.
Режим --source-first требует --prompt для инвентаря утверждений. Runner сохраняет исходный JSON, распределяет утверждения по типу и проверяет цитаты обычным способом. Команда score читает исходную квитанцию и повторяет распределение.
Время ограничивает старт запросов; один начатый HTTP может длиться ещё до 120 секунд.

Проставить все поля review-template и сохранить как review.json. Затем:

```powershell
& '.\.venv\Scripts\python.exe' -m backend.nightly_research score --gold examples/nightly-v1/d01.gold.json --response data/nightly/RUN/iteration-01/d01/response.json --review data/nightly/RUN/iteration-01/d01/review.json --output data/nightly/RUN/iteration-01/d01/metrics.json
```

Ночной исполнитель — локальная автоматизация Codex, агент читает память, выбирает
узкие эксперименты, вызывает Python, оценивает и пишет reports/YYYY-MM-DD.md.
Запланированная облачная задача ChatGPT сама по себе не получает локальный D:.
Для локальной автоматизации необходимы работающий компьютер, приложение, вход
в аккаунт и доступ в сеть; закрытое окно разговора не является обязательным.
Доступность следующего автономного срабатывания проверяется по фактическому журналу,
а не факту регистрации расписания. Пока не проверено старое «PSYdraft ночной аудит»,
новое расписание держать PAUSED, чтобы не создавать два исследовательских исполнителя.
08.11.2026 пользователь подтвердил отключение старого задания; новая heartbeat
автоматизация `conversation-assistant` создана ACTIVE на 23:00 по Москве и привязана
к текущему чату. Сохранённый automation.toml проверен. Первый heartbeat получен
08.11.2026 в 23:33:36 МСК и обработан: выполнена offline-проверка и подготовлен
пакет врача. Точность старта в 23:00 пока не подтверждена; факт одной регистрации
не является гарантией будущего исполнения. Новых API-генераций в эту ночь нет.
Поддерживаемого инструмента записи утреннего отчёта в обычный ChatGPT-проект в этой
сессии не найдено. Отчёт в Git и ответ автоматизации; не утверждать доставку в ChatGPT.

Публикация: только allowlist кода/синтетики/отчётов. Ни `git add .`, ни загрузки data,
.env, моделей, аудио, сессий и исходных бесед пациентов. Будущие улучшения — branch/PR
в conversation-assistant, никогда auto-merge. psydraft — отдельный потребитель.


## Безопасная предварительная диагностика — 29.11.2026

Перед генерациями доступ можно проверить один раз:
.venv/Scripts/python.exe -B -m backend.gigachat_diagnostics --output НОВЫЙ_ПУТЬ --max-seconds ОСТАТОК

Проверка использует штатный клиент, прямое HTTPS, включённый TLS, не генерирует.
Нужно не менее 245 оставшихся секунд под два штатных предела HTTP по 120 секунд.
Записываются только стадия configuration/oauth/models/other, allowlist категории,
числовой HTTP-код при наличии и время. Текст исключения/тело/URL/заголовки/секреты
не экспортируются. Вложенный OAuth-сбой сохраняет собственную стадию.
Диагностика относится только к preflight; ошибки live-runner не получают её
метаданные автоматически. Успешный список моделей не доказывает работу генерации.

Если ok=false, API текущего цикла остановить без повторов; не отправлять
исследовательские диалоги и не интерпретировать null метрик как 0/0/0.
При успехе пересчитать общий оставшийся бюджет перед backend.nightly_research
с --direct и --expected-model-revision. Неизвестные старые квитанции не повторять.

Если gh pr из-за GraphQL/сети недоступен, официальный gh api REST может работать.
Сначала проверить отсутствие PR для head, создавать с draft=true через JSON --input.
Коннектор GitHub может читать ветку, но не иметь права создания PR (403 integration).
При неоднозначном результате POST сначала проверить PR по head, не создавать дубликат.


Перед preflight после connection-сбоя доступен credential-free DNS/TCP скрипт:
.venv/Scripts/python.exe -B -m scripts.probe_gigachat_transport --output НОВЫЙ_ПУТЬ --max-seconds ОСТАТОК
Он проверяет только 5 фиксированных публичных hosts, без HTTP/TLS и изменения
настроек. Успех TCP не означает работу HTTPS, а --direct не обходит TUN ОС.


Для credential-free TLS/SNI проверки после успешного TCP:
.venv/Scripts/python.exe -B -m scripts.probe_gigachat_tls --output НОВЫЙ_ПУТЬ --max-seconds ОСТАТОК
Стандартное доверие + публичный CA проекта; .env/credentials не читаются.
DNS-worker включает время запуска процесса. Успех контрольного host не доказывает
работу GigaChat. Если текущий models не достиг проверенного TLS, preflight и
генерации не запускать; не отключать проверку сертификата ради продолжения.


## Проверенный раздельный маршрут —12.12.2026

Найдены работающие локальные входыVPN10809HTTP/10808SOCKS. Явный HTTP CONNECT
через10809 подтвердилTLS1.3 дляapi.giga.chat; OAuth должен оставаться прямым.
Системные настройки/.env не меняются. Номера портов перед следующим запуском
проверять структурированной выдачей Get-NetTCPConnection, затем credential-free TLS.
Табличный вывод разнотипных PowerShell-объектов способен скрыть порты.

После проверенного TLS новый preflight:
.venv/Scripts/python.exe -B -m backend.gigachat_diagnostics --api-proxy http://127.0.0.1:10809 --output НОВЫЙ_ПУТЬ --max-seconds ОСТАТОК

Live runner: обычный backend.nightly_research run с --direct
--api-proxy http://127.0.0.1:10809 --expected-model GigaChat-3-Ultra
и прежними budget/corpus/output flags. --direct здесь гарантирует прямой OAuth,
а API получает только ЯВНО указанный loopback proxy. TLS/hostname/NoRedirect
не отключаются, headers авторизации не логируются. Внешние proxy и credentials
в proxy URL отвергаются. Default без нового флага сохранён.
--expected-model проверяет каталог до первой генерации, --expected-model-revision
проверяет ответы. Не переключать Ultra на2Max/3.5. Не повторять pending.


## Офлайн-сравнение gap warnings — 13.12.2026

python -B -m scripts.evaluate_gap_state_guard --output НОВЫЙ_КАТАЛОГ
читает только заранее frozen synthetic examples/gap-state-v1 и3 сохранённых
ответа Ultra от12.12. Нужна Git-история baseline61bfe8a; SHA response/gold
сверяются с прежней оценкой. Никаких API-вызовов. TP/FP/FN этого18-case набора
относятся к обнаружению предупреждения, не клиническому извлечению.
Для чистого Git-архива tests без __init__.py: python -B -m unittest discover -s tests.
Если credential-free TLS через текущий proxy истёк, API-часть этого цикла
останавливается до OAuth. Результат preflight/свежих метрик остаётся null.


## Контекстный субъект короткого ответа —14.12.2026

python -B -m scripts.evaluate_family_answer_scope --output НОВЫЙ_КАТАЛОГ
проверяет24 frozen synthetic/старые JSON-записи +2 явных семейных mood +3
текущих own controls; без API и без требования Git-истории. Рубрикаv2 до
кода сохраняет явное «у вас»; v1 сохранена и считается отдельно.
Старое ambiguous_question_subject выводится как read-only уточнение в view:
обычная active/проекция исключает неподдержанное, facts/audit не переписываются.
include_conflicted — для явного разбора, не готового экспорта. Не принимать
NOT_ASSESSED за NEGATED/UNKNOWN и не объявлять воздержание семейным фактом.


## Парные свежие Ultra-ответы —15.12.2026

python -B -m scripts.evaluate_ultra_semantic_live --evidence
reports/evidence/fresh-ultra-2026-12-15 --output НОВЫЙ_КАТАЛОГ
проверяет SHA ответов/gold/review, независимые оценки, парные attach и
историю; API/credentials не читает. Raw nonclinical_metadata может иметь
TP/FP/FN без ошибки симптома, но provenance FAIL остаётся блокирующим.
Такой случай не включать в принятую проверочную группу; обе версии должны
отказать, нельзя вырезать строку ради прохождения. Неотправленные случаи
не FN модели. При source-gate сбое остановить API, не повторять тот же ответ.


## Явный физический интерфейс API — 16.12.2026

При проверенном зависании TLS через VPN доступен опциональный Windows-режим:
`--api-interface-index ИНДЕКС --api-source-address ЛОКАЛЬНЫЙ_IPv4` вместе с
`--direct` для nightly runner либо с теми же двумя флагами для diagnostics и
ручного collector. Индекс и IPv4 перепроверять по текущей сети; не сохранять
старое значение по умолчанию. Используется только сокет API, OAuth прямой,
TLS/hostname/NoRedirect и allowlist сохранены. С `--api-proxy` не совмещать.
Никакие системные маршруты, VPN или DNS этим флагом не меняются.

Сначала diagnostics с новым output и нулём генераций, затем строго та же
ожидаемая модель/ревизия. Ночной бюджет6calls не менялся. Отдельная дневная
ручная проверка16.12 имела заранее frozen12calls; это не ночной default.
`SYSTEM_V2` остаётся default; экспериментальныйV3 не принят после пропусков.

Часть про прежний строгий source-gate относится к raw audit. Отдельный
проверяемый `draft_result` использует [подготовитель](clinical-draft-safety.md)
с сохранённым raw и журналом действий; медицинская неверная цитата не принимается.


## Текстовые sources без меток — ночь 16.12.2026

Каждый source проверяется до создания API-клиента: явный synthetic=true,
согласованный revision/text_revision, корректные роли/ID и временные пары.
Отсутствующее время допустимо: link_sources выдаёт start/end=null и
not_available_text_only, не выдумывает аудиотайминг. Имеющиеся метки сохранены;
частичная пара, нечисло, бесконечность, обратный интервал или конфликт версий — отказ.

После сбоя API-часть ночи остановить даже при известной квитанции. Сохранённый
response можно оценивать/перепривязывать офлайн; это не новая генерация. Офлайн:
python -B -m scripts.evaluate_draft_fresh_control --evidence
reports/evidence/draft-fresh-control-2026-12-16 --output НОВЫЙ_КАТАЛОГ.
Для следующей ночи prepared manifest draft-fresh-control-remaining-v1 содержит
только nf02–nf06; nf01 уже получен и не должен автоматически повторяться.


## После приёмки17.12.2026

remaining-v1 теперь использованный набор: nf02–nf06 получены, nf01 не повторялся.
Не запускать его как свежий контроль. То же относится к ac01 и zc01–zc02.
Для следующей ночи выбирать новую гипотезу и новый frozen набор; существующие
ответы и gold только читать для регрессий. Текущий результат:389 тестов,
nf6=22/22 и24/24 размещений, конечные свежие2=8/8 и10/10 до их использования.
Ночной лимит6 не менялся; дневная ручная приёмка состояла из этапов6+2.
