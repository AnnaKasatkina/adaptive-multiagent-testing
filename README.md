# Адаптивное тестирование асинхронных мультиагентных систем

Feedback-guided testing of asynchronous multi-agent systems with event-driven simulation and reproducible execution traces.

Код ВКР «Разработка и исследование метода адаптивного тестирования асинхронных мультиагентных программных систем на основе обратной связи».

Стенд проверяет, как задержки сообщений и порядок событий влияют на взаимодействующих агентов. Он задаёт допустимое расписание, сохраняет решения среды и позволяет точно повторить траекторию или продолжить исполнение из сохранённого префикса.

| Компонент | Назначение |
| --- | --- |
| [Событийная лаборатория](laboratory/backend/src/cp1/) | «Локальный» и RAPS, транспорт FIFO, запись, проверка, повтор и ветвление |
| [Поисковый цикл](laboratory/backend/src/adaptive_search/) | Адаптеры «Локального», Max-Sum и маршрутизации, выбор испытаний и учёт затрат |
| [Поиск по банку исполнений](laboratory/backend/src/adaptive_search/finite/) | POOL-TAIL, фиксированный POOL и автоматические признаки поведения |
| [Max-Sum](laboratory/backend/src/adaptive_search/maxsum.py) | Асинхронное распределение каналов и точный эталон малой задачи |
| [Distance-vector](laboratory/backend/src/adaptive_search/distance_vector.py) | Распределённый Беллман — Форд до общего назначения, с проверкой по Дейкстре |
| [Веб-интерфейс](laboratory/frontend/) | Редактор условий консенсуса, просмотр исполнения и сохранённых сравнений |
| [Входные конфигурации](laboratory/scenarios/) | Малые примеры графов для запуска |
| [Тесты Python](laboratory/backend/tests/), [тесты TypeScript](laboratory/frontend/tests/) | Свойства алгоритмов, транспорта, повторения и поискового цикла |

## Установка и запуск

Нужны Python 3.12. Для интерфейса также нужны Node.js 22+ и pnpm 11. Из корня репозитория на Windows:

```powershell
.\laboratory\scripts\setup.ps1
.\laboratory\scripts\start.ps1
```

Страница доступна на <http://127.0.0.1:8765>. У `start.ps1` есть параметры `-Port` и `-DataPath`. Скрипт установки принимает явные пути `-PythonPath`, `-NodePath` и `-PnpmPath`.

Для расчётного режима в отдельном окружении Python 3.12:

```shell
python -m pip install -e "./laboratory/backend[test]"
python -m pytest laboratory/backend/tests -m "not spade"
python -m cp1 run --configuration laboratory/scenarios/ring-events.json --seed 42 --output local-data/ring.zip
python -m cp1 verify local-data/ring.zip
python -m cp1 replay local-data/ring.zip --output local-data/ring-replay.zip
python -m adaptive_search --algorithm maxsum --profile tree --trials 1 --warmup 1 --method independent --seed 42
python -m adaptive_search --algorithm distance-vector --profile development --trials 1 --warmup 1 --method independent --seed 42
```

`--algorithm local` включает «Локальный». `--profile development` выбирает рабочий пример адаптера. `--output local-data/search.json` сохраняет журнал одной сессии. Все параметры показывает `python -m adaptive_search --help`. Max-Sum и distance-vector доступны в расчётном режиме. Веб-интерфейс предназначен для консенсуса.

### Поиск по банку прошлых исполнений

Для поиска с фиксированным каталогом действий используется `adaptive_search.finite`. Сначала строится банк независимых опорных условий, затем метод выбирает ограниченное число вмешательств на новом условии.

```shell
python -m adaptive_search.finite collect --algorithm maxsum --families C --start-block 1000 --blocks 4 --demo --output local-data/maxsum-bank.json
python -m adaptive_search.finite search --bank local-data/maxsum-bank.json --family C --block 2000 --trials 4 --seed 42 --method automatic --output local-data/maxsum-auto.json
python -m adaptive_search.finite search --bank local-data/maxsum-bank.json --family C --block 2000 --trials 4 --seed 42 --method random --output local-data/maxsum-random.json
```

В этом коротком примере используется восемь действий. Для полного каталога уберите `--demo` и задайте `--trials 50` при поиске. Полный каталог содержит исходный запуск ROOT и 168 различных вмешательств: адресованные задержки и интервалы, изменения исходных данных и статического графа, сочетания этих операций. Опорный банк можно собрать для семейств C, D, E и F. Для `local` и `distance-vector` используется тот же командный интерфейс.

| Политика | Информация, доступная при выборе |
| --- | --- |
| `random` | Равномерный выбор из оставшихся действий |
| `pool-tail` | Проверенные исходы прошлых опытов и ответы текущей сессии |
| `pool-fixed` | Проверенные исходы банка, веса которого фиксированы |
| `automatic` | Признаки наблюдаемых траекторий и автоматически построенные категории |
| `automatic-residual` | Те же признаки с численным отклонением от эталона |
| `automatic-fixed` | Автоматический вариант с эталоном и фиксированными весами банка |

Автоматическая версия описывает каждое исполнение показателями изменений, возвратов и согласованности в пяти окнах времени. Необычность определяется расстоянием до опорных исполнений и редкостью группы. Число прототипов ограничивается эвристикой, зависящей от числа независимых опорных условий. Независимый монитор проверяет неблагоприятные исходы отдельно. Подготовка банка и проверка повторов требуют отдельных вычислений. Выходной JSON содержит выбранные действия, проверенные исходы, отпечатки и расходы на исполнение и проверку.

Для RAPS предусмотрен отдельный каталог из восьми временных конфигураций. Пример подключения через наблюдения:

```shell
python -m adaptive_search.finite collect --algorithm raps --configuration laboratory/scenarios/ring-events.json --blocks 4 --output local-data/raps-bank.json
python -m adaptive_search.finite search --bank local-data/raps-bank.json --family ring --block 2000 --trials 4 --method automatic --output local-data/raps-search.json
```

Новый исполнитель может использовать `adaptive_search.finite.automatic_session.train(reference, actions)` и `search(model, family, seed, budget, run)`. Каждая опорная запись содержит `family`, `block`, `action`, `times_ms`, `states`, `edges` и при необходимости `categorical` или `residual`. Допустим также компактный вектор, полученный из `observation.describe`. Callback `run(action)` запускает только выбранное вмешательство и возвращает наблюдение. Для построения и применения каталога вне поисковой сессии доступна команда `python -m adaptive_search.finite.onboard --help`.

## Архитектура

- `cp1.event_engine` выбирает времена в миллисекундах, доставляет сообщения через FIFO и записывает состояния. `cp1.event_validator` проверяет запись отдельно от исполнителя.
- `adaptive_search.search.Problem` задаёт общий контракт. Адаптер исполняет сценарий, строит предложения, повторяет запись и валидирует её. Политика работает через этот контракт.
- `adaptive_search.finite` реализует отбор по общему конечному каталогу. Модули `menu` и `subjects` материализуют и выполняют выбранные вмешательства, `pool_tail` и `search_automatic` выбирают испытания, `observation` и `typing_model` описывают поведение. Проверка численного исхода отделена от выбора.
- Сигналы сообщений находятся в `adaptive_search.fuzz_feedback`, предвестники точек ветвления — в `adaptive_search.early_cut`. Сравнение по обработанным событиям включает повтор префикса.
- «Локальный» основан на [mean_consensus_spade](https://github.com/AnnaKasatkina/mean_consensus_spade). Копия и лицензия сохранены в [vendor](laboratory/vendor/mean_consensus_spade/). RAPS опирается на [Spiridonoff и соавт.](https://jmlr.org/papers/v21/18-813.html), Max-Sum — на [Zivan и соавт.](https://drops.dagstuhl.de/entities/document/10.4230/LIPIcs.CP.2021.60).

Репозиторий содержит реализацию, тесты, входные конфигурации и файлы зависимостей. Результаты испытаний, отчёты, презентации и базы истории хранятся локально. Для выходных файлов предназначена игнорируемая папка `local-data/`.

## Лицензия

Код проекта распространяется по [лицензии MIT](LICENSE). Для включённой копии `mean_consensus_spade` сохранена [лицензия исходного проекта](laboratory/vendor/mean_consensus_spade/LICENSE).
