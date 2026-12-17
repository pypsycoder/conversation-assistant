# Conversation Assistant

Исследовательский модуль аккаунта pypsycoder: готовый русский текст беседы →
проверяемые жалобы, анамнез заболевания, анамнез жизни. Отдельный от PSYdraft
репозиторий; его формы и инфраструктура не меняются. ASR сейчас вне задачи.

## Проверенная версия от 17 декабря 2026 года

Текущий результат описан в [аудите проекта](reports/2026-12-17-project-audit.md).
Код проверен в ветке `fix/project-audit-2026-12-17`. Ветка `main` на дату проверки
содержала только исходную публикацию. Незавершённые PR не сливаются автоматически.

В чистой копии этой ветки с Python 3.11 и установленными зависимостями можно
воспроизвести проверки на готовом синтетическом тексте. Для этих команд ключ
и подключение к GigaChat не нужны.

```powershell
python -B -m unittest discover -s tests -q
$run = "data/nightly/audit-" + [guid]::NewGuid().ToString("N")
python -B -m scripts.verify_project_regressions --output $run --repetitions 7
python -B -m backend.clinical_semantic_cli extract --source examples/draft-fresh-control-v1/nf04.source.json --output "$run/nf04.json"
```

Первая команда в полной локальной рабочей папке обнаружит также старые
неопубликованные эксперименты. Для повторения именно проверок Git используйте
отдельную чистую копию или распакованный `git archive` этой ветки.

При передаче `--three-sections-result` нужен объект с полями `sections` и `gaps`
из `parsed` ответа. Объект `extraction_result` хранит оригинал. Для проверки
смотрите `draft_result`, `draft_row_reviews`, `draft_gap_reviews`, предупреждения
и историю в `clinical_view`. Спорные сведения требуют ручного решения.
Входы разных людей храните в отдельных записях. Повторное использование
`speaker_id` между диалогами одной записи означает того же говорящего.

## Исследовательские материалы

Начать с [отчёта 08.11.2026](reports/2026-11-08.md),
[методики](CLINICAL_EVALUATION.md), [памяти](RESEARCH_MEMORY.md),
[очереди](NEXT_EXPERIMENTS.md) и [инструкции запуска](docs/NIGHTLY_RUNBOOK.md).

В этой первой публикации отобраны существующий GigaChat-клиент и минимальные
зависимости прямого пути, новая система измерения, синтетический набор и тесты.
Остальная большая локальная исследовательская база не импортирована целиком.
Основа S, её зависимости и парный адаптер теперь импортированы выборочно.
Свежий замер и его ограничения: reports/2026-11-08-cycle-02.md.

Python 3.11+, `pip install -r requirements-research.txt`. Ключ хранится только
в локальном `.env` под одним из имён, поддержанных backend/gigachat.py.
При необходимости явно выполнить `python -m backend.setup_gigachat_ca` для
загрузки публичного CA в проект, без установки в ОС. TLS не отключать.

```powershell
python -m unittest tests.test_nightly_research tests.test_gigachat tests.test_three_sections -q
python -m backend.nightly_research run --output data/nightly/unique-smoke
python -m backend.nightly_research run --output data/nightly/unique-live --live --direct --max-calls 3 --max-tokens 60000 --max-seconds 300
python -m backend.s_direct_comparison --output data/nightly/unique-paired-smoke
python scripts/verify_cycle02.py
```

Синтетика: examples/nightly-v1. Новый runner по умолчанию НЕ вызывает API.
Результаты локально в data/nightly; символ `unique` нужно заменять новым ID.
Анонимизированные синтетические evidence нулевой итерации — reports/evidence/2026-11-08.
`python scripts/review_nightly_baseline.py` воспроизводит исходный подсчёт из них.

Пока это исследовательский прототип, не клинически валидированное приложение.
Правки врача, Session и перенос в PSYdraft не подключены к этому runner.
Прямой baseline v2 не объявляется лучше принятой локальной S. Не считать техническую
валидность JSON и цитат доказательством клинической достоверности.

Ночная локальная автоматизация настроена на 23:00 Europe/Moscow, не переносится
вместе с clone. Компьютер и приложение должны работать. Автоматическое слияние
в main запрещено.
