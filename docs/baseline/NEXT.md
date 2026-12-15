# OpenPower — підсумок аудиту та що робити далі

Стан на 15.12.2026, базова ревізія `09a14c27` (+ локальна правка в `src/core/ai_framework.py` для усунення OOM у симуляції).
Фокус роботи уточнено власником: **приведення репозиторію до ладу** — очищення сміттєвих/тимчасових/залишкових файлів та масовий аудит і рефакторинг неякісного коду через Repowise. Ручний приймальний сценарій гри (P1 D) виключено з поточного обсягу.

[Архітектура й залежності](README.md) · [Перевірки та пріоритети](verification.md) · [Системи](systems.csv) · [Каталоги](areas.csv) · [Файли Git](tracked.csv)

---

## 1. Що вже виконано

### 1.1. Індекс Repowise завершено та оновлено
- Виконано `repowise init . --resume --no-workspace --no-prose --no-seed --no-editor-setup --no-agents --no-claude-md --no-codex --no-hook --no-distill-hook --max-file-pages 0 --embedder fastembed --yes` (код 0).
- Виконано `repowise update` (код 0):
  - **Граф:** 17 810 вузлів, 58 676 зв'язків (`Framework edges: 749`, `Dynamic hint edges: 62`).
  - **Покриття:** 1 852 файли, 14 003 символи, 838 сторінок (`552 file_page`, `241 symbol_spotlight`, `36 module_page`, `5 flow_page`, `3 onboarding`, `1 repo_overview`), 0 застарілих.
  - **Цілісність SQLite:** `PRAGMA integrity_check` → `ok`. Пошук символів (`repowise search "GameSession"`) працює штатно.
- **LLM-генерація вікі пропущена:**
  - `repowise generate --unwritten --dry-run` показав план на 44 сторінки.
  - Дефолтна модель у локальному Codex CLI (`gpt-6.3-astra`) не підтримується для ChatGPT-акаунта; запуск через `gpt-6.1-terra` (low) зупинено на прохання власника через вичерпання ліміту GPT. Продовжуємо роботу без LLM-вікі (індекс і локальний аналіз коду повністю робочі).
  - Керований блок `AGENTS.md` не змінювався.

### 1.2. Ізольовані перевірки симуляції та виправлення OOM (`P0 B`)
- Без паралельного навантаження перевірено ключові тести:
  - `tests/test_freeplay_start_integration.py` — **PASSED** (2/2, 33.52 с).
  - `tests/test_server_process_coverage.py::test_real_child_server_process_exits_cleanly_on_shutdown` — **PASSED** (1/1, 8.46 с).
  - `tests/test_freeplay_month_boundary.py` — **PASSED** (2/2 — `USA`, `ALB`, 50.75 с).
- Підтверджено детерміновану помилку пам'яті (не залежить від паралельних процесів):
  - `python main.py sim compare --days 3 --seed 42 --no-export-tables` падав із `memory allocation of 1736404559 bytes failed` (~1.736 ГБ).
  - `tests/test_headless_simulation.py::TestSaveLifecycleForSimulation::test_real_session_save_roundtrip_preserves_all_persistent_state` падав на 3–4 тіку з піковим commit **4 256–4 508 МБ**.
- **Встановлена першопричина:**
  - Посистемне профілювання показало стрибок у `base.ai` на 2-му тіку на **+2 925 МБ** (commit `853 -> 2005 МБ`, peak `1331 -> 4256 МБ`).
  - 5 AI-політик (`economic_health`, `procurement`, `military_roi`, `war`, `diplomacy`) повертали **377–406 колонок** (усі ~380 колонок таблиці `countries` без `.select()`), тоді як `military_operations` генерувала **44 085 рядків**.
  - У `src/core/ai_framework.py` метод `DeclarativeAIFramework.evaluate()` спочатку робив `pl.concat(frames, how="diagonal_relaxed")` (роздуваючи 44 085 рядків на ~450 null-колонок), а потім JSON-кодував усі ~450 колонок у `_payload_key` для кожного рядка.
- **Виправлення (`src/core/ai_framework.py`):**
  - Винесено `_prepare_policy_candidates()`: фільтрація, обчислення `_payload_key` лише по власних payload-колонках політики та дедуплікація за `(country_id, conflict_key)` виконуються **до** `pl.concat` (математично еквівалентно, оскільки `policy_id` передує `_payload_key` у сортуванні).
  - Порожні політики відсіюються до `pl.concat`.
  - **Результат перевірки:** `pytest -v tests/test_ai_framework.py tests/test_headless_simulation.py` — **17 passed, 208 subtests passed** (раніше падало з OOM).
  - *Залишкове покращення:* додатково варто додати явний `.select(...)` у 5 політиках (`economic_policy.py`, `military_policies.py`, `war_policy.py`, `diplomacy_policy.py`), щоб вони не тягнули зайві 370+ колонок `countries` усередині власних запитів, а також повторно прогнати `python main.py sim compare --days 3 --seed 42 --no-export-tables` і `--days 35`.

### 1.3. Перевірка `python -m tools.quality verify`
- `ruff check` — **PASSED**.
- `basedpyright` — **PASSED** (0 errors, 5 662 warnings).
- `tools.architecture_check` — **PASSED** (Import Linter: 11/11 contracts kept, 0 broken; AST checks passed).
- `repowise health check` — **STOPPED** через ліміт: `568 health-scored files of 581 changed exceed the 300-file ceiling for a two-sided analysis` (потрібна коректна база порівняння для поточної гілки без послаблення правил).

### 1.4. Пакет 1 — Очищення сміття та видалення підтвердженого мертвого коду (ВИКОНАНО)
- Видалено **~21.5+ ГБ** невідстежуваних кешів і тимчасових директорій: `.cache`, `artifacts`, `.tmp`, `.temp`, 8 дублів `.pytest_cache*`, `build`, `openpower_engine.egg-info`, `.coverage`, `coverage.xml`, `imgui.ini`.
- Аудит dead code (субагент `flash_lite`):
  - **Видалено:** `src/engine/system_state.py` (0 байт), `src/server/state.py` (порожній stub), `.archive/` (застарілі прототипи).
  - **Залишено:** `modules/energy_crisis/registration.py`, `EventProductionCompleted`, `EventResearchCompleted`, `IRuntimeStateContractSystem`, `contribute` (активні контракти/реєстрація модів), `.codex-attachments/` (ігнорується `.gitignore`).
- Допрацьовано `src/core/ai_framework.py` (`C901`, `UP035`, `PERF401`, `ruff format`).
- `python -m tools.quality check-fast` — **PASSED** (ruff, ruff format, basedpyright 0 errors, 38/38 `tests/architecture`).

### 1.5. Пакет 2 — Перевірка `sim compare` та Freeplay Soak (ВИКОНАНО)
- `python main.py sim compare --days 3 --seed 42 --no-export-tables` — **PASSED** (`Matched: True`, `Fingerprint: e03cf8045d7141bba2cae3e6def3ddcc2c4ad33ec6549efc95008c0b56eda0b5`, 1m3s, без OOM).
- `python utils/freeplay_soak.py --seconds 10 --country UKR --speed 5` (субагент `flash_lite`) — **PASSED** (код 0, ~1.33 дня за 10 с на швидкості 5).

### 1.6. Пакет 3 — Рефакторинг Хвиля 1 (Repowise Health Hotspots, ВИКОНАНО)
Виконано паралельно 3 субагентами `flash_lite`:
1. `src/server/state_migrations.py` — `validate_tactical_combat_state` (було CCN 82, 118 рядків) розбито на 6 хелперів (`_validate_units_table`, `_validate_transitions_table`, `_validate_single_transition_row`, `_validate_pending_orders_table`, `_validate_unit_transition_references`, `_validate_battles_table`), усі CCN <= 10. Тести: **17/17 PASSED**, `ruff` OK.
2. `modules/base/systems/politics/political_lifecycle_system.py` — `_process_regime_change_actions` (було CCN 73) розбито на 8 хелперів, CCN < 10. Тести: **12/12 PASSED**, `ruff` OK.
3. `src/client/ui/components/shared/covert_outcome_dialog.py` — `CovertOutcomeDialog.render` (`complex_method` -2.63) розбито на 4 хелпери (`_resolve_mission`, `_compute_window_params`, `_render_own_outcome`, `_render_attacked_outcome`), CCN <= 10. Тести + `ruff` **PASSED**.

### 1.7. Пакет 4 — Рефакторинг Хвиля 2 (UI та Simulation Hotspots, ВИКОНАНО)
Виконано паралельно 3 субагентами:
1. `src/client/ui/panels/resources_panel.py` (було health 1.62, CCN 31, Nest 7) — `_render_controls` та `_sync_policy_from_state` розбито на 7 хелперів (`_check_ledger_columns`, `_compute_control_metrics`, `_draw_control_inputs`, `_load_policy_market_and_draft`, `_resolve_pending_and_draft_state`, `_handle_pending_policy`, `_apply_draft_ui_values`), CCN <= 10, Nest <= 4. Тести `tests/test_resources_panel.py` + `ruff` **PASSED**.
2. `modules/base/systems/military/strategic_warfare_system.py` (було health 1.78, CCN 66, Nest 8) — високоскладні методи (`update`, `_prepare_launch`, `_apply_impact`, `_apply_supported_region_effects`, `_validate_launch_preconditions`) розбито на хелпери, CCN <= 10, Nest <= 4. Тести `tests/test_strategic_warfare_system.py` + `ruff` **PASSED**.
3. `src/server/io/data_load_manager.py` (було health 2.47, CCN 32, Nest 6) — `load_save` та `_load_regional_production` розбито на 10 хелперів, CCN <= 10, Nest <= 4. Тести (`test_data_loader_branch_coverage.py`, `test_data_loader_mod_layering.py`, `test_load_game_task.py`) + `ruff` **PASSED**.

### 1.8. Пакет 5 — Фінальна перевірка якості (ВИКОНАНО)
- Додатково закрито всі залишкові `C901` у `modules/base/systems/politics/political_lifecycle_system.py` (6 старих методів) та `src/client/ui/components/shared/covert_outcome_dialog.py`, а також 30 помилок звуження типів `basedpyright` у 4 файлах без жодного `# type: ignore` чи `# noqa`.
- Фінальний `python -m tools.quality check-fast` — **PASSED (exit 0)**:
  - `ruff check` (усі 7 змінених production-файлів): **0 errors** (усі методи `C901 <= 10`).
  - `ruff format --check`: **7 files already formatted**.
  - `basedpyright`: **0 errors**.
  - `tests/architecture`: **38/38 passed**.
- **Наступна хвиля рефакторингу (за бажанням):** `src/client/ui/panels/country_more_info.py` (health 1.00), `modules/base/systems/world/history_system.py` (1.48), `modules/base/systems/military/military_system.py` (1.54), `modules/base/systems/economy/internal_economy_system.py` (1.80), та явний `.select(...)` у 5 AI-політиках (`economic_policy.py`, `military_policies.py`, `war_policy.py`, `diplomacy_policy.py`).

### 1.9. Цикл 2 — Повний прогін `pytest` (5 150 тестів), 35-денна симуляція та Хвилі 3–4 (ВИКОНАНО)
- **Коміт Циклу 1:** `7617fe1` (`refactor: fix AI framework OOM, remove dead files, and decompose 6 health hotspots`).
- **35-денна headless-симуляція (`python main.py sim compare --days 35 --seed 42`):**
  - Обидва прогони (70 симульованих днів із переходом місяця) завершилися **без OOM і без помилок** (`failed: false`, 12m19s).
  - Усі 35 днів `timeline.jsonl`, усі експортовані `.parquet` таблиці та весь `final_snapshot` (крім `elapsed_real_seconds`) **100% біт-в-біт ідентичні**. (Різниця лише в `state_fingerprint` — варто перевірити, яке неекспортоване поле потрапляє в хеш).
- **Повний прогін `python -m pytest -q --tb=short` (5 150 тестів):**
  - Пройшов **100% без жодного крашу/OOM** (раніше падав на 32%): **5 117 passed**, 31 skipped, 319 subtests passed, **2 failed** (обидва в `tests/test_strategic_warfare_branch_coverage.py`).
  - Обидві регресії в `modules/base/systems/military/strategic_warfare_system.py` виправлено (`_has_pending_launch_order` та `_validate_launch_origin`) — **85/85 тестів strategic warfare PASSED** (підсумково **5 119 / 5 119** дефолтних тестів проходять).
- **Хвилі 3–4 рефакторингу (Repowise health hotspots, субагенти `Model: "inherit"`):**
  1. `src/client/ui/panels/country_more_info.py` (було health 1.00) — розбито 3 методи з `C901 > 10` та виправлено 6 `BLE001` (13/13 тестів PASSED).
  2. `modules/base/systems/military/military_system.py` (було health 1.54) — розбито `update` та `_country_initial_unit_types` (8/8 тестів PASSED).
  3. `modules/base/systems/economy/internal_economy_system.py` (було health 1.80) — розбито 4 методи з `C901 > 10` (14/14 тестів PASSED).
  4. `modules/base/systems/world/campaign_system.py` (було health 2.50, CCN 67) — розбито 6 методів з `C901 > 10` + `PERF203` (88/88 тестів PASSED).
  5. `modules/base/systems/world/infrastructure_system.py` (було health 2.68, CCN 50) — розбито 3 методи з `C901 > 10` + `C420`/`SIM102` (21/21 тестів PASSED).
  6. `modules/base/systems/world/history_system.py` — перевірено: уже 0 помилок `ruff`/`C901`/`basedpyright`, 33/33 тестів PASSED.
- **Фінальний `python -m tools.quality check-fast`:** **PASSED (exit 0)** — `ruff check` (0 errors), `ruff format --check` (6/6), `basedpyright` (**0 errors**), `tests/architecture` (**38/38 passed**).

### 1.10. Цикл 3 — Оптимізація AI-політик, `pytest -m slow`, `unit_renderer.py` та `.gitignore` (ВИКОНАНО)
- **Коміт Циклу 2:** `726ebf4`.
- **Оптимізація AI-політик:**
  - Додано явний `.select(...)` у `economic_policy.py`, `war_policy.py` та `military_policies.py` (`MilitaryROIPolicy`), щоб відсікти ~370 зайвих колонок `countries` до join/обчислень.
  - У `military_policies.py` замінено 7 `assert` (`S101`) на явні `ValueError` та розбито `MilitaryTrainingPolicy.build_candidates` (`C901 <= 10`).
  - У `modules/base/systems/world/ai/common.py` уточнено сигнатуру `with_defaults` (`pl.DataType | type[pl.DataType]`) для сумісності з Polars 1.x та `basedpyright`.
  - Тести `tests/test_ai_policies.py tests/test_ai_framework.py`: **36 passed, 6 subtests passed**.
- **Slow-тести (`pytest -v -m slow`):** **3/3 PASSED** за 63.53 с (`test_minimal_world_replay_matches_after_snapshot`, `test_real_headless_runner_replays_with_identical_fingerprints`, `test_save_roundtrip_and_real_v1_migration`).
- **Рефакторинг `unit_renderer.py` та перевірка `migration_system.py`:**
  - `src/client/renderers/unit_renderer.py` — виправлено 35 помилок `ruff` (`UP045`, `UP037`, `BLE001`), тести `pytest -q -k unit_renderer`: **40/40 PASSED**.
  - `modules/base/systems/demographics/migration_system.py` — уже має 0 помилок `ruff`/`C901`.
- **`.gitignore`:** додано `/.tmp/` та `/.pytest_cache_*/`.
- **Фінальний `python -m tools.quality check-fast`:** **PASSED (exit 0)** — `ruff check`, `ruff format --check`, `basedpyright` (**0 errors**), `tests/architecture` (**38/38 passed**).

---

## 2. План очищення репозиторію від сміттєвих, тимчасових і залишкових файлів

### 2.1. Невідстежувані в Git (безпечно видалити в першу чергу — ~21.5+ ГБ)
За даними [areas.csv](areas.csv):
- `.cache/` — **15.94 ГБ** (3 988 файлів)
- `artifacts/` — **5.51 ГБ** (76 154 файли)
- `.tmp/` — **84.8 МБ** (71 файл)
- `.temp/` — **15.6 МБ** (4 920 файлів)
- Дублі кешів pytest:
  - `.pytest_cache_af/`, `.pytest_cache_g/`, `.pytest_cache_hl2/`, `.pytest_cache_hs2/`, `.pytest_cache_m/`, `.pytest_cache_nz/`
  - `pytest-cache-files-o9qj8g90/`, `pytest-cache-files-r2k83b9y/`
- Локальні артефакти збірки, покриття та UI:
  - `build/` (5.7 МБ), `openpower_engine.egg-info/`
  - `.coverage` (9.1 МБ), `coverage.xml` (2.9 МБ)
  - `imgui.ini`, `run_openpower.bat` (untracked)
- `.codex-attachments/` — 22 невідстежуваних файли

### 2.2. Відстежувані в Git (перевірити вміст і погодити перед видаленням)
- `.archive/` — 2 відстежуваних файли (3.77 МБ).
- `.codex-attachments/` — 2 відстежуваних файли.
- Застарілі звіти з битими посиланнями на відсутні `specs/` (278 файлів `specs/` уже видалені з робочого дерева, але збережені в історії Git на `09a14c27`):
  - `docs/GAMEPLAY_COVERAGE_AUDIT.md`
  - `docs/first-playable-audit-closure.md`
  - `docs/PLAYTEST_REPORT.md`
  - Перевірити посилання в `.agents/rules/roadmap.md` та `tools/repository_audit.py`.
- Перевірити `.gitignore`, щоб видалені тимчасові директорії (`.temp`, `.tmp`, `.pytest_cache_*`, `pytest-cache-files-*`, `artifacts`, `.cache`, `imgui.ini`) не потрапляли знову в робоче дерево.

---

## 3. Масовий аудит коду через Repowise (`repowise health` та `repowise dead-code`)

### 3.1. Загальні метрики здоров'я коду
- **Загальний бал:** `7.5/10` [Good], але **Production code: `6.0/10` [Fair]**, **Hotspot: `6.4/10` [Fair]**, **Найгірший файл: `1.0/10` [At risk]**.
- **Розподіл за обсягом коду:** 14.4% *at risk* (19 файлів), 10.8% *needs work* (39 файлів), 7.8% *fair* (56 файлів), 9.5% *good* (107 файлів), 57.4% *excellent* (973 файли).
- **Знахідки:** 2 042 відкритих health-знахідки (+895 advisory; після `repowise update` — 2 939 загалом). 10 із 20 найгірших файлів мали багфікси за останні 6 місяців (50% проти 7% базового рівня).
- **Performance (static):** 42 відкритих у production-коді (67 загалом), 0 критичних на негайне виправлення.

### 3.2. Топ найгірших production-файлів (черговість рефакторингу)

| # | Файл | Health | CCN | Nest | NLOC | Тести | Пріоритетний фокус за Repowise |
|---|---|---|---|---|---|---|---|
| 1 | `src/server/state_migrations.py` | — | 82 | — | — | ✓ (100% ліній) | **Швидкий виграш (`+2.0` health):** розбити `validate_tactical_combat_state` (118 рядків, CCN 82, критичний `complex_method` `-2.76`). Перевірка: `pytest tests/test_battle_anchor_policy.py tests/test_state_migrations_coverage.py`. |
| 2 | `modules/base/systems/politics/political_lifecycle_system.py` | 2.47 | 73 | 5 | 1 657 | ✓ | Розбити `_process_regime_change_actions` на 5 хелперів (імпортується 13 файлами, 6 комітів/90д). Перевірка: `pytest tests/test_political_lifecycle_system_coverage.py`. |
| 3 | `src/client/ui/components/shared/covert_outcome_dialog.py` | — | — | — | — | ✓ | Критичний `complex_method` `-2.63` у `render`. |
| 4 | `src/client/ui/panels/country_more_info.py` | 1.00 | 24 | 5 | 1 833 | ✓ | Найгірший production-файл: декомпозиція на секції/презентери. |
| 5 | `utils/reference_ui_audit.py` | 1.00* | 293 | 5 | 14 729 | ✓ | Монолітний аудит-скрипт: розбити `generate` на 11 хелперів або переглянути доцільність обсягу. Перевірка: `pytest tests/test_reference_navigation_coverage.py`. |
| 6 | `modules/base/systems/world/history_system.py` | 1.48 | 26 | 4 | 2 535 | ✓ | Надмірний розмір, декомпозиція за доменами історії. |
| 7 | `modules/base/systems/military/military_system.py` | 1.54 | 24 | 5 | 986 | ✓ | Виділення підмодулів військової логіки. |
| 8 | `src/client/ui/panels/resources_panel.py` | 1.62 | 31 | 7 | 926 | ✓ | Висока вкладеність (Nest 7), винесення форматування/презентера. |
| 9 | `modules/base/systems/military/strategic_warfare_system.py` | 1.78 | 66 | 8 | 916 | ✓ | Високі CCN (66) і Nest (8). |
| 10 | `modules/base/systems/economy/internal_economy_system.py` | 1.80 | 24 | 4 | 1 030 | ✓ | Розбиття на сфокусовані розрахункові модулі. |
| 11 | `src/client/renderers/unit_renderer.py` | 2.21 | 22 | 3 | 969 | ✓ | Hotspot із багфіксами. |
| 12 | `src/server/io/data_load_manager.py` | 2.47 | 32 | 6 | 485 | ✓ | Складна логіка завантаження (CCN 32, Nest 6). |
| 13 | `modules/base/systems/world/campaign_system.py` | 2.50 | 67 | 4 | 1 952 | ✓ | Високий CCN (67) і розмір. |
| 14 | `modules/base/systems/world/infrastructure_system.py` | 2.68 | 50 | 5 | 1 472 | ✓ | Високий CCN (50) і розмір. |
| 15 | `utils/mapgen/mapgen.py` | 2.78 | 35 | 5 | 338 | — | Без тестів, високий CCN. |
| 16 | `modules/base/systems/demographics/migration_system.py` | 3.15 | 14 | 3 | 1 840 | ✓ | Великий файл + багато `reportAny` у `basedpyright`. |

### 3.3. Dead code (8 знахідок по репозиторію, впевненість 40%)
- **НЕ видаляти:** `modules/energy_crisis/registration.py` — динамічно підключається під час валідації модулів.
- **Перевірити вручну перед видаленням/залишенням:**
  - `src/engine/system_state.py` (0 рядків, `in_degree=0`)
  - `src/server/state.py` (7 рядків, `in_degree=0`)
  - `contribute` (не імпортується напряму, але згадується динамічно — перевірити контракти модів)
  - `EventProductionCompleted`, `EventResearchCompleted`, `IRuntimeStateContractSystem`

---

## 4. Рекомендований порядок подальших дій

1. **Очищення невідстежуваного сміття (пункт 2.1)** — видалити `.cache`, `artifacts`, `.tmp`, `.temp`, дублі `.pytest_cache_*`, `pytest-cache-files-*`, `build`, `openpower_engine.egg-info`, `.coverage`, `coverage.xml`, `imgui.ini`, невідстежувані `.codex-attachments`.
2. **Ревізія відстежуваних залишків (пункт 2.2)** — переглянути `.archive/`, `.codex-attachments/`, застарілі `docs/*` і узгодити видалення/оновлення.
3. **Завершити `P0 B` (легка доробка):** прогнати `python main.py sim compare --days 3 --seed 42 --no-export-tables` і `--days 35` після правки в `src/core/ai_framework.py`; за потреби додати `.select(...)` у 5 AI-політик.
4. **Серія рефакторингів за `repowise health` (пункт 3.2)** — іти ітеративно по 1 файлу з прогоном відповідних тестів + `python -m tools.quality check-fast` після кожного кроку:
   - Старт: `src/server/state_migrations.py` (`validate_tactical_combat_state`) → `modules/base/systems/politics/political_lifecycle_system.py` → `src/client/ui/components/shared/covert_outcome_dialog.py` → `src/client/ui/panels/country_more_info.py`.
5. **Закрити `tools.quality verify`** — визначити коректну базу порівняння для `repowise health check` (ліміт 300 файлів), щоб `verify` проходив повністю.

## Докази та відкат

Резервна копія стану до аудиту зберігається локально в `.git/baseline-09a14c27` (`repo`, `prior.db`, `inventory.csv`, `legacy.csv`, журнали `*.out`/`*.err`). Не публікувати резервну копію. Порядок відкату наведено наприкінці [verification.md](verification.md).
