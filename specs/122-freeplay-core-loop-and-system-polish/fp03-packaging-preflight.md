# FP-03 — передзбірковий аудит пакування (read-only preflight)

**Дата:** 13 грудня 2026 року
**Поточна база плану (поточна робоча гілка):** `1a435ce` (попередній read-only preflight зафіксовано на `ed4c7d36`)
**Статус FP-03:** preflight завершено, роботу над кодом відновлено (закрито підготовчий крок root-паритету у `1a435ce`); **приймання та реальне пакування FP-03 не розпочато** (лишається фінальним етапом і не авторизоване/не запускалося).

Початковий передзбірковий аудит (`ed4c7d36`) фіксував лише перевірені read-only факти: під час того preflight жодні пакети не встановлювалися, збірка чи пакування не запускалися, вихідний код не змінювався. Подальше точкове доопрацювання коду (root-паритет у `1a435ce`) задокументовано нижче.

**Повний автоматизований прогін 14 грудня 2026 року.** На `main` (`f96751c6`) з локальними ресурсами `.codex` команда `python -m tools.quality test` завершилася з кодом 0 за 534,82 с. Пройшли 5 072 тести, зокрема всі 13 у `test_freeplay_*`. Відмов немає, 31 тест пропущено, 3 виключено, 116 попереджень. Це окремий запуск pytest. Ліміт Repowise у `verify` залишається. FP-03 та FP-08 відкриті.

## Перевірені факти середовища та коду

- **Середовище та пакувальники:** у репозиторії наявне `.venv` із Python `3.14.1`; активний глобальний Python також `3.14.1`. Жоден пакувальник (`PyInstaller`, `Nuitka`, `cx_Freeze`, `py2exe`, `briefcase`) не встановлений.
- **Версія рушія та маніфест модів:**
  - `read_engine_version(project_root)` читає `pyproject.toml` і за відсутності повертає `0.1.0`.
  - `mods.json` керує активними модами й за відсутності безпечно повертає `["base"]`.
  - `modules/base/mod.toml` має `api_version = 1` і не задає меж `min`/`max` версії рушія.
- **Динамічні імпорти та інвентар `modules/base`:**
  - `src/engine/mod_manager.py` динамічно імпортує `modules.<mod>.registration`.
  - `src/modding/client_extensions.py` динамічно імпортує клієнтські модулі презентації.
  - Інвентар `modules/base`: `170` `.py`, `210` `.toml`, `39` `.json`, `253` `.png`, `62` `.tsv`, `34` `.md`, `2` `.ttf`, `2` `.mp3`, по `1` `.csv`, `.npz`, `.gz`, `.txt`, `.zip`; `261` кеш-файл `.pyc` потрібно виключити з бандла.
- **Сторонні та GIS-залежності:**
  - Незалежний AST-скан показав, що сторонні імпорти в `modules/base` — це `numpy` і `polars`, обидва також імпортуються із `src`; ексклюзивних для `modules/base` сторонніх імпортів немає. Динамічні модулі та не-`.pyc` дані все одно потребують явного збору в бандл.
  - Установлені GIS-пакети: `geopandas 1.2.0`, `pyogrio 0.13.0`, `pyproj 3.8.0`, `rasterio 1.5.2`, `shapely 2.2.0`.
  - Незалежний скан `main.py`, `src`, `modules` і `tools` не виявив жодного GIS-імпорту в runtime гри (ігровий runtime залишається вільним від GIS). Попередній звіт був неповним, оскільки скан не охоплював `utils/`: в офлайн-утилітах розробника/даних `utils/mapgen/mapgen.py` імпортує `geopandas` і `rasterio`, `utils/import_historical_region_population.py` імпортує `rasterio`, а `utils/import_historical_region_biomes.py` імпортує `shapely` (`basedpyright` також включає `utils/`). Обидва тестові модулі використовують ці шляхи: `tests/test_historical_region_biomes.py` імпортує `shapely`, а `tests/test_historical_region_population.py` імпортує утиліту на базі `rasterio`. Отже, GIS-пакети не слід видаляти повністю — їх винесено з runtime `[project].dependencies` до опційної групи `gis` та dev-груп (`[project.optional-dependencies].gis`, `[project.optional-dependencies].dev`, `[dependency-groups].gis` і `[dependency-groups].dev`).
- **Ризики для коректності коду та планування перед збіркою:**
  - **Виконано (`1a435ce`, схвалено Neon APPROVE):** `main.py` спершу додає директорію скрипта до `sys.path` перед імпортом `src.*`, а далі використовує `ProjectPaths.root()` через `resolve_root_dir()` для канонічного `ROOT_DIR` з ідемпотентним додаванням, зберігаючи CLI/UI, мультипроцесинг і вивід профілювання; `tests/test_main_profiling.py` перевіряє dev-паритет і заморожений режим через monkeypatch `sys.frozen`, `sys.executable` та кешу кореня без перезавантаження (`tests/test_main_profiling.py` + `tests/test_cache_service_coverage.py`: 27 passed; `tools.quality check-fast`: exit 0 — Ruff/format pass, basedpyright 0 errors/5 659 warnings, architecture 38 passed; external-CWD `python -P <worktree>\main.py --help`: exit 0; повний `tools.quality verify`, збірка, UI та soak не запускалися).
  - **Виконано (відокремлення GIS-залежностей, схвалено Neon APPROVE):** `pyproject.toml` прибрав `geopandas`, `rasterio`, `shapely` із runtime `[project].dependencies`, виніс їх в опційну групу `gis`, включив у pip `dev`, а `[dependency-groups].gis` включено з `dev` (офлайн-утиліти `utils/` та тести збережено). Перевірено: `uv lock --offline` (exit 0), `uv lock --check --offline` (exit 0), два тестові модулі історичних регіонів (`9 passed` через спільний інтерпретатор `.venv` із CWD цього worktree), `tools.quality check-fast` (exit 0 — Ruff/format pass, BasedPyright 0 errors / 5 659 warnings, architecture 38 passed). Повний `tools.quality verify`, пакування/збірка, запуск UI та soak не запускалися; приймання пакета **FP-03** залишається **Не розпочато**.
  - **Виконано (портативна політика шляхів і `imgui.ini`, схвалено Neon APPROVE):** обрано портативну політику даних для першої іграбельної версії — налаштування, збереження, телеметрія та `imgui.ini` зберігаються у `<exe_dir>/user_data`, кеш — у `<exe_dir>/.cache`; пакет розпаковується й запускається із каталогу з правами запису користувача (не `Program Files`), без fallback на `%LOCALAPPDATA%` у межах цього scope. `ImGuiService` приймає `ini_path` і вимикає CWD-запис за замовчуванням (`""`), а `MainWindow` передає `config.user_data_dir / "imgui.ini"`. Перевірено: цільові тести — `34 passed`; `git diff --check` — passed; `tools.quality check-fast` — exit 1 на етапі Ruff (`98` зауважень у 4 змінених Python-файлах, серед яких як наявні раніше неторкані legacy-зауваження лінтера, так і `5` нових попереджень `S101` на ідіоматичних pytest `assert`; подальші етапи format, basedpyright і architecture не запускалися, оскільки Ruff зупинив harness). Повний `tools.quality verify`, збірка пакета, запуск UI та soak не запускалися; приймання пакета **FP-03** залишається **Не розпочато**.
  - **Виконано (точкове виправлення Ruff у `main.py` та повна верифікація, схвалено Neon APPROVE):** у `main.py` додано однорядкове `# noqa: E402` на `from src.core.paths import ProjectPaths` після необхідного `sys.path` bootstrap без ширшого приглушення Ruff чи рефакторингу. Перевірено: цільові тести root-паритету (`tests/test_main_profiling.py` + `tests/test_cache_service_coverage.py`) — `27 passed`; цільовий repo-wide Ruff для `main.py` — passed; external-CWD `python -P <worktree>/main.py --help` — exit 0; `git diff --check` — passed. `tools.quality verify` завершився з кодом `1` на етапі Repowise health (`557 changed files exceeds the 300-file ceiling`) після успішного проходження repo Ruff, strict changed-file Ruff, formatter, BasedPyright (`0` помилок / `5 659` попереджень) та архітектури (`11 kept, 0 broken`); security та інтегрований у `verify` pytest не запускалися. Окремий повний `tools.quality test`: `5 050 passed, 19 failed, 31 skipped, 3 deselected` (`5 100 selected`), `117 warnings`, `583.11s` — усі `19` відмов у `test_gml_rows.py` / `test_reference_navigation_coverage.py` виникли в окремій робочій копії без локальних файлів `.codex`. У головній копії на `adcea2d1` Neon повторив обидва модулі — **89 пройшли, 0 відмов, 0 пропущено** за 11,30 с. `utils/reference_paths.py` знаходить `sp2_ui_catalog.json` та файли `sp2_*` за суфіксом. Для повторення потрібні ці локальні ресурси. На цьому етапі перевірено лише два модулі. Збірка пакета, запуск UI та soak не виконувалися; приймання **FP-03** залишається **Не розпочато**.
  - **Примітка щодо `GameConfig`:** `user_data` і `.cache` тримаються під `project_root` (у пакованій версії це `<exe_dir>`).
  - Сумісність пакувальників і нативних wheel-пакетів із Python `3.14` не підтверджена.
  - `modules/base` та всі потрібні в runtime типи ресурсів мають бути явно включені в пакет.
- **Примітка щодо рев’ю:** незалежний перегляд початкового підсумку Hydrogen повернув `REVISE` через пропуск перевірок `mods.json`, ексклюзивних імпортів і runtime-використання GIS. Усі ці прогалини закрито наведеними вище перевіреними фактами.

## План пакування та ризики збірки (лише планування, без реалізації)

- **Пакувальник (заплановано):** PyInstaller `>=6.15` у режимі `one-dir`. Файл `.spec` та додавання залежності до `pyproject.toml`/`uv.lock` **відкладено до авторизації збірки**.
- **Інтерпретатор Python:** метадані `pyproject.toml` лишаються `requires-python >=3.10` (classifiers лише `3.10`–`3.12`); локальний `3.14.1` **не є доказом сумісності пакувальника**. Точний інтерпретатор фіксується лише в майбутньому середовищі збірки (старт із `3.14.x`, fallback на `3.12`/`3.13` у разі відмови нативних wheel-пакетів або пакувальника).
- **Склад runtime-бандла (перевірено vs заплановано):**
  - *Перевірено в коді:* точка входу `main.py`, маніфест `mods.json` (активний лише `base`), явні динамічні імпорти `modules.<active>.registration` та `modules.<active>.client_presentation` (`src.cli` — звичайний lazy-імпорт, не випадок `importlib` hidden-import), GIS-пакети опційні/інструментальні та виключені з runtime.
  - *Заплановано до включення в бандл:* `main`, `mods.json`, `modules/base` (код + `mod.toml` + `registration.py` + `client_presentation.py` + data/assets), `src/client/renderers/shaders`, `src/client/ui/layouts`.
- **Важливий ризик лише для збірки (`_internal` vs `contents_directory='.'`):** `ProjectPaths.root()` у замороженому режимі повертає `Path(sys.executable).parent`, тоді як PyInstaller 6+ у `one-dir` за замовчуванням кладе дані в `exe_dir/_internal`. Під час першої авторизованої збірки перевірити це; переважно використати `contents_directory='.'`, щоб тримати ресурси поруч із exe, інакше розділити read-only корінь бандла та записуваний корінь профілю. **Зараз не реалізовувати.**
- **Відкладені перевірки лише на етапі збірки (після авторизації):**
  1. Макет замороженого кореня та даних (`exe_dir` / `_internal` / `contents_directory='.'`).
  2. Динамічні імпорти (`modules.<active>.registration`, `modules.<active>.client_presentation`).
  3. Нативні DLL та контекст Arcade/OpenGL/imgui.
  4. `multiprocessing` (`spawn`) + IPC.
  5. Шейдери та ресурси (`shaders`, `layouts`, `modules/base`).
  6. `save/load` на чистому профілі.
  7. Запуск із зовнішнього CWD без сторонніх записів у CWD.
  8. Далі — офлайн-приймання **FP-08**. (Жодної збірки, UI-прогону чи soak-тесту зараз не виконується.)
- **Офіційні посилання:**
  - [PyInstaller (Python 3.8–3.15)](https://github.com/pyinstaller/pyinstaller)
  - [PyInstaller 6.15.0 CHANGES (підтримка Python 3.14)](https://pyinstaller.org/en/v6.15.0/CHANGES.html)
  - [PyInstaller Releases (актуальний 6.22.3)](https://github.com/pyinstaller/pyinstaller/releases)
  - [Nuitka 4.2 (підтримка Python 3.14; не обрано)](https://nuitka.net/posts/nuitka-release-42.html)

## Упорядковані наступні кроки (без виконання зараз)

1. **Поточний стан:** попередню зупинку зафіксовано; користувач відновив активну роботу над кодом (root-паритет закрито в `1a435ce`).
2. **Перед будь-яким фінальним пакуванням і під час окремо авторизованої збірки:** `PyInstaller >= 6.15` у режимі `one-dir`, політику інтерпретатора та runtime-маніфест уже заплановано; перед фактичним пакуванням зберегти портативну політику записуваних шляхів (`<exe_dir>/user_data` для налаштувань, збережень, телеметрії та `imgui.ini`; `<exe_dir>/.cache` для кешу; запуск із каталогу з правами запису користувача, без `Program Files` і без `%LOCALAPPDATA%` fallback) і відокремлення GIS-залежностей від runtime (виконано в `pyproject.toml`/`uv.lock` через `gis` та `dev`-групи), а під час окремо авторизованої збірки налаштувати та верифікувати `.spec` і остаточно визначити розкладку `_internal` vs `contents_directory='.'`.
3. **Лише після повного приймання коду та окремого пізнішого дозволу користувача:** виконати пакування/збірку Windows-пакета (**FP-03**).
4. **Після FP-03:** виконати офлайн-перевірку пакета на чистому профілі (**FP-08**): розпакувати пакет у каталог із правами запису, запустити із зовнішнього CWD та переконатися, що налаштування, save/load, телеметрія, `imgui.ini` і кеш залишаються в `<exe_dir>/user_data` та `<exe_dir>/.cache`, а в CWD не створюється `imgui.ini` чи інші випадкові записи.

Годинний UI-тест FP-05 вилучено з плану за рішенням користувача.
