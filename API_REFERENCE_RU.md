# Справочник API gpoa_lib

Этот документ описывает все публичные классы и функции, экспортируемые пакетом
`gpoa_lib`.  Обзор высокого уровня см. в `README.md`; инструкции по разработке
плагинов --- в `PLUGIN_DEVELOPMENT_GUIDE.md`.

---

## Содержание

1. [Result](#result)
2. [ApplierResult / ItemStatus](#applierresult--itemstatus)
3. [PluginStatusItem / PluginStatusResult / aggregate_status](#pluginstatusitem--pluginstatusresult--aggregate_status)
4. [StorageAdapter](#storageadapter)
5. [StorageWriter](#storagewriter)
6. [ApplierRunner](#applierrunner)
7. [ApplierPluginRunner / PluginRegistration](#applierpluginrunner--pluginregistration)
8. [plugin (абстрактный базовый класс)](#plugin)
9. [FrontendPlugin](#frontendplugin)
10. [applier_frontend](#applier_frontend)
11. [DualContextApplier](#dualcontextapplier)
12. [plugin_manager](#plugin_manager)
13. [Dconf_registry](#dconf_registry)
14. [GppStateManager](#gppstatemanager)
15. [DynamicAttributes / RegistryKeyMetadata](#dynamicattributes--registrykeymetadata)
16. [Типы данных](#типы-данных)
17. [Фильтры (FilterChecker)](#фильтры)
18. [TimedExecution](#timedexecution)
19. [Вспомогательные функции](#вспомогательные-функции)
20. [Раскрытие Windows-переменных](#раскрытие-windows-переменных)
21. [Функции путей](#функции-путей)

---

## Быстрый импорт

```python
from gpoa_lib import (
    Result,
    ApplierResult,
    ItemStatus,
    PluginStatusItem,
    PluginStatusResult,
    aggregate_status,
    StorageAdapter,
    StorageWriter,
    ApplierRunner,
    ExecutionContext,
    ApplierPluginRunner,
    PluginRegistration,
    FrontendPlugin,
    applier_frontend,
    DualContextApplier,
    Dconf_registry,
    GppStateManager,
    DynamicAttributes,
    RegistryKeyMetadata,
)
```

---

## Result

`gpoa_lib.result.Result`

Типобезопасная обёртка возвращаемых значений для операций gpoa_lib.
Следует тому же шаблону, что и `Result` в Rust/Go: успешные операции
несут `data`, неудачные --- `error`.

### Конструктор

```python
Result(ok, data=None, error=None)
```

| Параметр | Тип    | Описание |
|----------|--------|----------|
| `ok`     | `bool` | Успешность операции. |
| `data`   | any    | Данные при успешном результате. |
| `error`  | `str`  | Описание ошибки при неудаче. |

### Методы класса

#### `Result.ok_result(data=None)`

Создать успешный результат.

**Возвращает:** `Result`

#### `Result.fail(error)`

Создать неудачный результат.

| Параметр | Тип                    | Описание |
|----------|------------------------|----------|
| `error`  | `str` или `Exception` | Описание ошибки. |

**Возвращает:** `Result`

### Атрибуты

| Атрибут | Тип    | Описание |
|---------|--------|----------|
| `ok`    | `bool` | `True` при успехе, `False` при неудаче. |
| `data`  | any    | Данные; при ошибке применения здесь также сохраняется `ApplierResult`. |
| `error` | `str`  | Строка ошибки (имеет смысл только при `ok=False`). |

### Использование

```python
result = runner.run('control')
if result:
    print('Применено:', result.data)
else:
    print('Ошибка:', result.error)
```

---

## ApplierResult / ItemStatus

`gpoa_lib.applier_result.ApplierResult`

Статус выполнения, возвращаемый applier'ами и плагинами. Содержит информацию
об успешности, ошибках и пропущенных элементах.

### ApplierResult

| Атрибут | Тип   | Описание |
|---------|--------|----------|
| `name` | `str` | Имя applier/плагина (`'control'`, `'cifs'`, ...). |
| `status` | `str` | Общий статус: `'applied'`, `'partial'`, `'failed'`, `'skipped'`, `'not_implemented'`. |
| `items` | `list[ItemStatus]` | Детали по каждому элементу. |
| `error` | `str` или `None` | Общая ошибка; `skipped()` также дублирует здесь причину пропуска для совместимости. |
| `metadata` | `dict` | Дополнительные данные. |

**Свойства:**

| Свойство | Тип | Описание |
|----------|-----|----------|
| `applied_count` | `int` | Кол-во успешно применённых элементов. |
| `failed_count` | `int` | Кол-во проваленных. |
| `skipped_count` | `int` | Кол-во пропущенных. |

**Фабричные методы:**

| Метод | Описание |
|--------|----------|
| `ApplierResult.applied(name, items=None)` | Успешный результат. |
| `ApplierResult.skipped(name, reason='')` | Намеренный пропуск с необязательной причиной. |
| `ApplierResult.failed(name, error)` | Критическая ошибка. |
| `ApplierResult.not_implemented(name)` | Заглушка (applier не отслеживает статус). |

Счётчики вычисляются по `items`, а не по общему статусу. `failed(name, error)`
не создаёт элементов: `status='failed'` с `failed_count=0` означает общий отказ
обработчика, не успех. Проверяйте `status`, `error` и детали элементов вместе.
У пропуска `error` тоже может быть непустым; причину обозначает
`metadata['skip_reason']`.

Необязательные metadata для CLI и барьера ранних плагинов:

- `policy_diagnostic`: явно безопасная причина для вывода. Не помещайте сюда
  исходные значения, настройки ОС или произвольный текст исключений backend.
- `blocked=True`: CLI не создал/не применил обработчик после ошибки захвата
  исходного состояния. Неуспешные отдельные ключи при этом не выдумываются.
- `optional_policy_skips=True`: partial содержит отвергнутые строки, не сбои
  операций. Такой результат может разрешать Packages по правилам ранних результатов.
  См. [правила ранних результатов](PLUGIN_DEVELOPMENT_GUIDE_RU.md#фазы-выполнения-и-предварительные-требования-packages).

### ItemStatus

| Атрибут | Тип   | Описание |
|---------|--------|----------|
| `key` | `str` | Идентификатор элемента (registry path, file path, unit name). |
| `action` | `str` | Действие: `'set'`, `'create'`, `'delete'`, `'skip'`, `'copy'`. |
| `result` | `str` | Результат: `'success'`, `'failed'`, `'skipped'`. |
| `detail` | `str` | Доп. информация (exit code, текст ошибки). |

### Использование

```python
from gpoa_lib import ApplierRunner

runner = ApplierRunner(data=my_dict)
result = runner.run('control')
if not result:
    print('Ошибка:', result.error)
if result.data is not None:
    status = result.data  # ApplierResult
    print(f'{status.name}: {status.status}')
    print(f'  применено: {status.applied_count}')
    for item in status.items:
        if item.result == 'failed':
            print(f'  ОШИБКА: {item.key} — {item.detail}')
```

---

## PluginStatusItem / PluginStatusResult / aggregate_status

`gpoa_lib.plugin_status`; также экспортируются из `gpoa_lib`.
Наблюдения о соответствии отделены от `ApplierResult`: успешное применение не
доказывает соответствие, а проверка соответствия не применяет политику.

```text
PluginStatusItem(key, status, detail='', data={})
PluginStatusResult(name, status, items=(), detail='', metadata={}, schema_version=1)
aggregate_status(name, keys, items, *, status=None, detail='', metadata=None)
```

Словари по умолчанию выше обозначают новые, а не общие контейнеры.
`key` — полный логический путь **значения** реестра. `data` содержит выбранные
checker факты, `metadata` описывает наблюдение. Для любого вердикта, кроме
`compliant`, обязателен непустой текст `detail`. Допустимы только:

| Вердикт | Значение |
|---------|----------|
| `compliant` | Все выбранные параметры проверены и соответствуют ожиданиям. |
| `non_compliant` | Проверенные параметры не соответствуют ожиданиям. |
| `partial` | Полностью проверенная смесь соответствующих и несоответствующих объектов/параметров. **Не** неполное покрытие. |
| `error` | Ошибка наблюдения, входных данных, жизненного цикла или контракта отчёта не позволяет подтвердить соответствие. |
| `not_implemented` | Checker/capability не поддерживает выборку; это не успех. |

`bool(report)` и `report.is_compliant` истинны только для корректного непустого
отчёта `compliant`, содержащего только compliant items. Это не флаги успеха
транспорта. Модели проверяют представление, но не наблюдения и покрытие выборки.

`aggregate_status` требует непустой точный list/tuple `keys` и один типизированный
item на каждый ключ. Сопоставление без учёта регистра, результат — в порядке
выборки. Отсутствующие, повторные, посторонние и некорректные items, а также
противоречащий им необязательный `status` дают `error`; посторонние/неоднозначные
факты и дополнительные данные уровня отчёта отбрасываются. Error приоритетнее
unsupported, тот — проверенных смесей. Пустой общий `error`/`not_implemented`
разворачивается в поключевые вердикты при известной выборке. Если ограниченный
отчёт невозможно представить, возвращается общая ошибка без items.
Функция не читает политики/ОС и не вызывает плагин.

Обе модели имеют `to_dict()` и `from_dict(payload)`. Сериализованный отчёт
содержит ровно `schema_version`, `name`, `status`, `items`, `detail`, `metadata`;
item — ровно `key`, `status`, `detail`, `data`. Лишние/отсутствующие поля,
некорректные типы и версии схемы вызывают `ValueError`. Версия схемы — целое `1`.
Items хранятся как tuple; входные данные и сериализованный результат рекурсивно
отделены копированием. Вложенные факты остаются изменяемыми и повторно
проверяются при сериализации. Допустимы только точные встроенные JSON-типы:
dict со строковыми ключами, list, str, int, конечные float, bool и `None`;
без преобразований, copy hooks и циклов. Полный compact UTF-8 отчёт ограничен
1 МиБ и глубиной 32 (глубина корня 0). Валидация **не удаляет секреты**:
checker обязан безопасно выбирать факты, пути, причины и metadata, а потребитель
должен учитывать конфиденциальность отчётов.

Ограниченное исполнение описано в [runner.status](#проверка-соответствия-без-применения),
отдельный непродуктивный fixture — в
[EXAMPLES.md](EXAMPLES.md#read-only-compliance-with-the-reference-checker).

---

## StorageAdapter

`gpoa_lib.storage.storage_adapter.StorageAdapter`

Легковесный автономный читатель данных политик.  Загружает данные реестра из
бинарной базы dconf или из обычного словаря Python и предоставляет тот же
интерфейс запросов, который ожидают встроенные применители (`filter_hklm_entries`,
`get_entry` и т.д.).  В отличие от `Dconf_registry`, не хранит глобальное
состояние.

### Конструктор

```text
StorageAdapter(db_name=None, uid=None, prefix=None, keys=None, data=None,
               *, db_path=None)
```

| Параметр  | Тип         | Описание |
|-----------|-------------|----------|
| `db_name` | `str` или `None` | Имя файла базы данных в `/etc/dconf/db/`. |
| `uid`     | `int` или `None` | UID пользователя; при указании определяется пользовательский путь dconf. |
| `prefix`  | `str` или `None` | Префикс пути реестра; сохраняются только ключи под этим префиксом. |
| `keys`    | `list[str]` или `None` | Точные пути ключей реестра для извлечения; пустой список отключает этот фильтр. |
| `data`    | `dict` или `None` | Словарь для использования напрямую (без доступа к dconf). |
| `db_path` | `str`, `os.PathLike` или `None` | Абсолютный путь к бинарному файлу dconf; используется буквально, без суффикса UID. |

`db_path` передаётся только по имени и несовместим с `db_name` и `data`.
Без него сохраняется прежний приоритет `data` над `db_name`. Следует указывать
не более одного из `prefix` или `keys`. Для пустых фильтров и словарных значений
действуют [ограничения legacy-фильтрации](#ограничения-фильтрации-storageadapter), описанные ниже.

### Фабричные методы

#### `StorageAdapter.from_dict(data)`

Создать адаптер из обычного словаря Python.

```python
adapter = StorageAdapter.from_dict({
    'Software/BaseALT/Policies/Control': {
        'sshd-gssapi-auth': '1',
    }
})
```

| Параметр | Тип    | Описание |
|----------|--------|----------|
| `data`   | `dict` | Вложенный словарь, сопоставляющий пути реестра с `{имя: значение}`. |

**Возвращает:** `StorageAdapter`

---

#### `StorageAdapter.from_dconf_db(db_name, uid=None)`

Загрузить данные политик из бинарной базы dconf.

```python
adapter = StorageAdapter.from_dconf_db('policy')
adapter = StorageAdapter.from_dconf_db('policy', uid=1000)
```

| Параметр  | Тип        | Описание |
|-----------|------------|----------|
| `db_name` | `str`      | Имя файла базы данных в `/etc/dconf/db/`. |
| `uid`     | `int`      | Необязательный UID пользователя. Читает `/etc/dconf/db/policy{uid}`. |

**Возвращает:** `StorageAdapter`

**Требует:** пакеты GObject Introspection для GVdb и GLib.

**Разрешение путей:**
- `from_dconf_db('policy')` → `/etc/dconf/db/policy`
- `from_dconf_db('policy', uid=1000)` → `/etc/dconf/db/policy1000`
- `from_dconf_db('local')` → `/etc/dconf/db/local`

---

#### `StorageAdapter.from_dconf_path(db_path, *, prefix=None, keys=None)`

Читает бинарную базу по абсолютному пути, с необязательной выборкой по префиксу
или точным ключам. Без фильтрации native-значения GVariant сохраняются; у
необязательных legacy-фильтров есть [ограничения для словарных значений](#ограничения-фильтрации-storageadapter).
Отсутствующий, недоступный или повреждённый файл вызывает ошибку, а не чтение
пустых данных или системной базы. Чтение не подключает базу к профилю dconf.

```python
adapter = StorageAdapter.from_dconf_path('/absolute/private/policy',
    keys=['Software/Example/count'])
```

**Возвращает:** `StorageAdapter`

---

#### `StorageAdapter.from_dconf_db_prefix(db_name, prefix, uid=None)`

Загрузить из базы dconf, оставив только ключи под указанным префиксом.
См. [ограничения legacy-фильтрации](#ограничения-фильтрации-storageadapter) для
словарных значений и пустых выборок.

```python
adapter = StorageAdapter.from_dconf_db_prefix('policy',
    'Software/BaseALT/Policies/Control')
```

| Параметр  | Тип        | Описание |
|-----------|------------|----------|
| `db_name` | `str`      | Имя файла базы данных в `/etc/dconf/db/`. |
| `prefix`  | `str`      | Префикс пути реестра для фильтрации. |
| `uid`     | `int`      | Необязательный UID пользователя. |

**Возвращает:** `StorageAdapter`

---

#### `StorageAdapter.from_dconf_db_keys(db_name, keys, uid=None)`

Загрузить из базы dconf, оставив только перечисленные ключи, если список непустой.
**Пустой список отключает этот фильтр, а не выбирает пустой набор.**

```python
adapter = StorageAdapter.from_dconf_db_keys('policy', [
    'Software/BaseALT/Policies/Control/sshd-gssapi-auth',
    'Software/BaseALT/Policies/Control/ldap-tls-check',
])
```

| Параметр | Тип         | Описание |
|----------|-------------|----------|
| `db_name` | `str`      | Имя файла базы данных в `/etc/dconf/db/`. |
| `keys`    | `list[str]` | Точные пути ключей реестра для извлечения; пустой список оставляет источник без фильтрации. |
| `uid`     | `int`      | Необязательный UID пользователя. |

**Возвращает:** `StorageAdapter`

---

### Ограничения фильтрации StorageAdapter

Эти фильтры общие для конструктора и фабрик с выборкой из базы или абсолютного
пути. Они не эквивалентны строгому отбору значений в `ApplierPluginRunner` либо
explicit-режиме `ApplierRunner`.

- Пустой или отсутствующий `keys` не включает фильтр точных ключей. Без непустого
  `prefix` сохраняется весь источник. Отклоняйте пустую выборку вызывающего кода
  до обращения к этому API, если она должна означать отсутствие работы.
- Фильтры рекурсивно разворачивают словари. Для
  `{'Software/Example': {'object': {'key': 'value'}}}` выбор точного ключа
  `Software/Example/object` возвращает `{}`, а выбор этого префикса даёт
  `{'Software/Example/object': {'key': 'value'}}`, не исходное значение объекта.
  Для сохранения исходных словарных значений используйте `get_dict()` без
  фильтрации либо строгую выборку runner для поддержанных маршрутов применения.

---

### Методы запросов

#### `filter_hklm_entries(startswith)`

Возвращает список объектов `PregDconf`, имя ключа которых начинается с
`startswith`.  Завершающий символ `%` в `startswith` удаляется перед
сопоставлением.

```python
for entry in adapter.filter_hklm_entries('Software/BaseALT/Policies/Control'):
    print(entry.keyname, entry.valuename, entry.data)
```

| Параметр     | Тип    | Описание |
|-------------|--------|----------|
| `startswith` | `str`  | Префикс пути реестра. Завершающий `%` допускается и удаляется. |

**Возвращает:** `list[PregDconf]`

---

#### `filter_hkcu_entries(startswith)`

Псевдоним для `filter_hklm_entries`.  Адаптер не различает кусты HKLM / HKCU.

**Возвращает:** `list[PregDconf]`

---

#### `filter_entries(startswith)`

Псевдоним для `filter_hklm_entries`.

**Возвращает:** `list[PregDconf]`

---

#### `get_hklm_entry(hive_key)`

Получить одну запись в виде объекта `PregDconf`.

| Параметр   | Тип   | Описание |
|------------|-------|----------|
| `hive_key` | `str` | Полный путь реестра, напр. `Software/BaseALT/Policies/Control/sshd-gssapi-auth`. |

**Возвращает:** `PregDconf` или `None`

---

#### `get_hkcu_entry(hive_key)`

Псевдоним для `get_hklm_entry`.

**Возвращает:** `PregDconf` или `None`

---

#### `get_entry(path, preg=True)`

Получить одну запись или необработанное значение.

| Параметр | Тип    | Описание |
|----------|--------|----------|
| `path`   | `str`  | Полный путь реестра. Обратные слеши нормализуются. |
| `preg`   | `bool` | Если `True` (по умолчанию), возвращает `PregDconf`. Если `False` --- необработанное значение. |

**Возвращает:** `PregDconf` | any | `None`

---

#### `get_key_value(key)`

Сокращение для `get_entry(key, preg=False)`.

**Возвращает:** необработанное значение или `None`

---

#### `get_dict()`

Возвращает **глубокую копию** внутреннего словаря данных.  Безопасно передавать
в плагины или изменять без влияния на адаптер.

```python
data = adapter.get_dict()
# data --- независимая копия
```

**Возвращает:** `dict`

---

#### `check_enable_key(key)`

Проверяет, является ли значение ключа реестра «истинным».  Распознаёт строковые
значения `True`, `true`, `TRUE`, `yes`, `Yes`, `enabled`, `enable`, `Enabled`,
`Enable`, `1` и ненулевые целые числа.

**Возвращает:** `bool`

---

## StorageWriter

`gpoa_lib.storage.storage_writer.StorageWriter`

Записывает данные политик в произвольную базу dconf и компилирует её.

### Конструктор

```text
StorageWriter(db_name=None, uid=None, *, db_path=None)
```

| Параметр  | Тип    | Описание |
|-----------|--------|----------|
| `db_name` | `str`  | Имя базы данных в `/etc/dconf/db/`. Например, `'local'` записывает в `/etc/dconf/db/local.d/local.ini`. |
| `uid`     | `int`  | Необязательный UID пользователя, добавляемый к `db_name` для всех операций записи. Пользовательскую базу с произвольным именем читайте по итоговому имени, например `StorageAdapter.from_dconf_db('local1007')`. |
| `db_path` | `str`, `os.PathLike` или `None` | Абсолютный путь выходного бинарного файла, без суффикса UID. |

Укажите либо `db_name`, либо именованный `db_path`, но не оба. Для `db_path`
исходный файл — `<db_path>.d/<basename>.ini`; компилируется только эта база.
Общий `dconf update` не запускается, файл не подключается к активному профилю.
См. [пример временной базы](EXAMPLES.md#temporary-dconf-database-by-absolute-path).

Каждый вызов `write()` или `write_keys()` **сливает** новые данные с
существующим INI-файлом. Дублирующиеся секции никогда не создаются.
Используйте `clear()` для очистки базы.
`write()`, `write_keys()`, `delete_keys()` и `clear()` возвращают объект записи
для цепочек вызовов, в том числе когда удалять нечего.

### Методы

#### `write(data)`

Записать вложенный словарь `{секция: {ключ: значение}}` в INI-файл базы данных
и создать записи блокировок.

```python
writer = StorageWriter('local')
writer.write({
    'Software/BaseALT/Policies/Control': {
        'sshd-gssapi-auth': '1',
    }
})
writer.compile()
```

| Параметр | Тип    | Описание |
|----------|--------|----------|
| `data`   | `dict` | Вложенный словарь секций и пар ключ-значение. |

---

#### `write_keys(keys_dict)`

Записать плоский словарь `{полный_путь: значение}`.  Пути разделяются по
последнему `/` на секцию и имя значения.

```python
writer = StorageWriter('local')
writer.write_keys({
    'Software/BaseALT/Policies/Control/sshd-gssapi-auth': '1',
    'Software/BaseALT/Policies/Control/ssh-gssapi-auth': 'enabled',
})
writer.compile()
```

| Параметр     | Тип    | Описание |
|--------------|--------|----------|
| `keys_dict`  | `dict` | Плоский словарь, сопоставляющий полные пути реестра со значениями. |

---

#### `delete_keys(keys)`

Удалить указанные ключи из INI-файла базы данных.  Перезаписывает файл,
исключая перечисленные ключи.

| Параметр | Тип         | Описание |
|----------|-------------|----------|
| `keys`   | `list[str]` | Полные пути реестра для удаления. |

---

#### `clear()`

Удалить INI-файл базы данных. Скомпилированная бинарная база не затрагивается;
вызовите `compile()` после очистки для её перегенерации.

Возвращает `self` для цепочки вызовов.

```python
writer.clear().write({'Section': {'key': 'val'}}).compile()
```

---

#### `compile()`

При успехе возвращает `None`. При ненулевом коде завершения (даже без stderr)
выбрасывает `subprocess.CalledProcessError`, после 30 секунд —
`subprocess.TimeoutExpired`, при невозможности запуска компилятора — `OSError`.
Прямые вызовы `Dconf_registry.dconf_update()` сохраняют обработку ошибок только
через журнал, если не передать `strict=True`.

Скомпилировать базу данных из INI-источников, выполнив `dconf compile`.

---

## ApplierRunner

`gpoa_lib.applier_runner.ApplierRunner`

Высокоуровневый фасад для создания и запуска встроенных применителей.
Обрабатывает создание `StorageAdapter`, внедрение дополнительных аргументов
(username, file_cache) и журналирование ошибок.

### Конструктор

```text
ApplierRunner(db_name=None, uid=None, data=None, force=False, *,
               activation='policy', db_path=None, registry_profile=False)
```

| Параметр  | Тип         | Описание |
|-----------|-------------|----------|
| `db_name` | `str` или `None` | Имя базы dconf (передаётся в `StorageAdapter`). |
| `uid`     | `int` или `None` | UID пользователя. |
| `data`    | `dict` или `None` | Словарь; при указании доступ к dconf не выполняется. |
| `force`   | `bool` | Legacy-флаг, передаваемый только применителям с атрибутом `force`. Не выбирает источник данных, не обходит условия включения и не гарантирует повторное применение. По умолчанию `False`. |
| `activation` | `str` | `policy` сохраняет прежние условия включения. `explicit` разрешён только адаптированным компонентам; не является авторизацией или повышением привилегий. |
| `db_path` | `str`, `os.PathLike` или `None` | Абсолютный путь бинарной базы в обоих режимах активации; несовместим с `db_name` и `data`. UID не меняет этот путь. |
| `registry_profile` | `bool` | Явно читать эффективный профиль dconf целевой машины/пользователя; несовместим с `data`, `db_name` и `db_path`. Читается при каждом создании/запуске, без изменения активации. По умолчанию `False`. |

### Активация policy и explicit

`ExecutionContext(activation='policy')` — неизменяемый параметр доверенного
вызывающего кода, а не ключ реестра. Обычный `gpoa`/GPO остаётся в режиме policy.
Адаптированный конструктор получает контекст **до** вычисления включённости.
Explicit обходит только переключатель модуля/GlobalExperimental, не подставляет
GPO-флаги и не меняет смысл параметров вроде `Enabled=0`. `force` — отдельный флаг.

Первый встроенный пилот — **только машинный NTP**. Firewall, KDE и остальные
неадаптированные компоненты отклоняются до чтения источника и создания объекта.
User NTP и произвольные префиксы пока не поддерживаются.

```python
from gpoa_lib import ApplierRunner

runner = ApplierRunner(activation='explicit', data={
    'Software/Policies/Microsoft/W32time/Parameters': {'Type': 'NTP'},
    'Software/Policies/Microsoft/W32time/TimeProviders/NtpClient': {'Enabled': 1},
})
checked = runner.check('ntp')  # Только маршрут/возможность; без чтения источника и записей.
if not checked:
    raise RuntimeError(checked.error)
result = runner.run('ntp')    # Реально запускает уже настроенный клиент.
if not result:
    raise RuntimeError(result.error)
```

Explicit строго читает переданный словарь (даже `{}`), базу по имени, `db_path`
или явно выбранный `registry_profile` с сохранением native-типов, без fallback
к другому источнику; передаёт только
заявленные ветки/выбранные точные ключи. Выборка должна содержать все зависимости.
До команд создание проверяет операцию и необходимые бинарники: `Type=NTP`,
ровно один client/server `Enabled`, целое/строковое `0/1`. Client `0/1`
останавливает/запускает существующую конфигурацию; server `0` выбирает роль
клиента, server `1` также использует один адрес `NtpServer=host,flags`.
Прежний writer **не** использует адрес в client-операции, поэтому такие назначения,
списки серверов, неизвестные поля и неполный ввод отклоняются, а не игнорируются.
Реальная синхронизация часов этим не подтверждается.

Explicit-операции роли выполняют `control chrony client/server`, затем
`systemctl try-restart chronyd`, не полагаясь на неявный рестарт helper.
Отключение серверного доступа не запускает остановленный демон. При включении
сервера выбранный источник добавляется/активируется **после** рестарта.
Существующий источник (ответ Chrony `511`, exit 1) допустим, остальные ошибки
означают отказ. Общего `chronyc offline` нет. Адрес задаётся в runtime, а не
сохраняется в `chrony.conf`; рестарт роли перечитывает настроенные источники и
может удалить другие runtime-only источники. Повторный вызов восстанавливает
выбранный источник.

В режимах policy и explicit `run()` успешен только при структурированном
`applied`, отсутствии ошибки и результате `success` у всех items; отрицательный результат сохраняется в
`Result.data`. Проверяется отчёт обработчика, а не каждая команда или итоговое
состояние ОС. В частности, legacy NTP в policy-режиме игнорирует ненулевые коды
команд и может вернуть `applied` после отказа `systemctl` или `chronyc`.
Explicit NTP проверяет эти коды с описанным исключением для уже существующего
источника. Ошибки, выброшенные при создании/применении, превращаются в неуспешный
результат `run()`; граница исключений policy-mode `create()` описана ниже.
Это меняет прежний policy-контракт успешного вызова; см. примечание
о совместимости в разделе `run()`. Условия активации policy не изменены. Старый
`run_auto()` возвращает имя, а не результат, поэтому в explicit отклоняется: используйте
`check()`/`run()`. Нет автоматического retry/rollback, разрешения конфликтов
writers или атомарности цепочки команд. Авторизация остаётся обязанностью
вызывающего приложения, например Alterator.

### Имена выходных файлов Polkit

`ApplierRunner` и `ApplierPluginRunner` используют отдельные API-файлы Polkit,
включая результаты `create()`, именованные вызовы и поддержанные автоматические
или key-batch вызовы. Три имени Machine:

- `49-z-gpupdate-api-49-gpoa_disk_permissions.rules`
- `49-z-gpupdate-api-49-alt_group_policy_permissions.rules`
- `49-z-gpupdate-api-47-alt_group_policy_permissions.rules`

SDK и CLI используют общие шаблоны; User-имя кодируется как строка JavaScript.
Имена выбирает точка входа SDK, а не `activation`, ключ
реестра или источник `data`, `db_name`, `db_path`, `registry_profile`. Поддержанные
контексты исполнения и проверки включённости сохраняются. Вызовы обновляют один
набор API-файлов, без отдельного имени на каждый вызов или клиент SDK.

Обычный `gpoa` сохраняет штатные имена ГП. Очистка пустого шаблона удаляет только
файлы выбранного пространства имён, не перебирая весь каталог правил. API-имена
следуют после всех пяти встроенных Machine/User-имён ГП; если оба правила дают
решение по одному действию, раньше срабатывает правило ГП согласно обычному
порядку Polkit. Посторонние правила администратора сохраняют нативный порядок.

**Обновление:** старые API-файлы под штатными именами автоматически неотличимы
от выходов ГП. Повторите применение обновлённым SDK до первой полной очистки ГП.
Автоматического переименования или принятия старых файлов нет. Прежние записи
журнала Polkit не используются; не удаляйте общую базу resource-state.

Ошибка шаблона или подготовленной публикации даёт failed-элемент и неуспешный
результат `run()`. Ошибка записи не обрезает рабочее правило. Публикация атомарна
для отдельного файла, а не транзакция между тремя API-файлами.

### Методы

#### `create(applier_name, prefix=None, keys=None)`

Создать экземпляр применителя без его запуска.

```python
runner = ApplierRunner(data=my_dict)
try:
    result = runner.create('control')
except Exception as exc:
    print('Ошибка создания:', exc)
else:
    if result:
        print('Создан:', type(result.data).__name__)
    else:
        print('Не удалось создать:', result.error)
```

| Параметр        | Тип         | Описание |
|-----------------|-------------|----------|
| `applier_name`  | `str`       | Ключ во внутренней карте применителей (см. таблицу ниже). |
| `prefix`        | `str`       | Фильтр источника в policy-режиме: к нормализованному префиксу добавляется буквальное `applier_name`. Ветку обработчика не меняет; в explicit запрещён. |
| `keys`          | `list[str]` | Фильтр точных ключей в policy: `[]` отключает выборку, не применение. В explicit переданная выборка должна быть непустой. |

**Возвращает:** `Result` --- `result.data` содержит экземпляр применителя при успехе.

В policy-режиме неизвестное имя даёт неуспешный `Result`, но ошибки чтения
источника и конструктора могут выйти как исключения. Explicit-mode `create()`
преобразует такие ошибки в неуспешный `Result`. Метод `run()` обрабатывает ошибки
создания и применения в обоих режимах; используйте его, если объект не нужно
проверять до применения. Прямой `result.data.apply()` не использует эту границу
преобразования ошибок runner.

Фильтрация по префиксу регистрозависима. Например,
`prefix='Software/MyOrg/Policies'` с обработчиком `'control'` выбирает
`Software/MyOrg/Policies/control`, но Control продолжает читать
`Software/BaseALT/Policies/Control`. Это не API переноса ветки; обработчик может
остаться без входных данных. Используйте `keys` в канонических ветках либо
`StorageAdapter`, отфильтрованный по фактической ветке обработчика.

---

#### `run(applier_name, prefix=None, keys=None)`

Создать применитель и вызвать его метод `apply()`. В обоих режимах активации
`result.ok` и `bool(result)` истинны только для `ApplierResult` со статусом
`applied`, без общей ошибки и только с успешными элементами. Частичное применение,
ошибка, пропуск, неподдерживаемый обработчик и неструктурированный ответ не являются
успехом. Ошибки создания и применения возвращаются как неудачный `Result`;
отмена выполнения продолжает распространяться вызывающему коду.

В policy-режиме `keys=[]` означает отсутствие фильтра точных ключей, не no-op.
Без фильтра по префиксу это может применить все настроенные входы обработчика.
Проверяйте пустые выборки до вызова `run()`.

Полный `ApplierResult` остаётся в `result.data` как при успехе, так и при отказе.
Краткая причина находится в `result.error`, причины отдельных отказов — в
`result.data.items[*].detail`. Для control сохраняются причины отсутствия facility,
неверного состояния, ошибки команды и timeout. Ошибка команды включает код
завершения и до 4096 байт stderr с отметкой об усечении.
При timeout останавливается собственная группа процессов команды control.
Это не откатывает выполненные изменения и не останавливает независимо управляемые службы.

**Изменение совместимости:** в policy-режиме `run()` больше не считает успешным
вызов с неполным применением или ответом `None`. Для отображения частичного
прогресса и всех отказов нужно читать `result.data` даже при ложном `result`.
Прямые вызовы применителей и переключатели политик не изменены. `run_auto()`
по-прежнему возвращает имя маршрута, а не признак успешного применения;
для получения результата используйте `run()`.

```python
runner = ApplierRunner(data=my_dict)
result = runner.run('control')
if not result:
    print('Ошибка:', result.error)

if result.data is not None:
    print(result.data.status, result.data.applied_count)
    for item in result.data.items:
        if item.result != 'success':
            print(item.key, item.result, item.detail)

runner.run('gsettings')  # Читает канонические ветки обработчика из my_dict.
```

**Возвращает:** `Result`

---

#### `resolve(key_or_prefix)`

Определить имя применителя по пути ключа реестра или префиксу.  Сравнение
нечувствительно к регистру и нормализует обратные слеши.

```python
>>> ApplierRunner.resolve('Software/BaseALT/Policies/Control/sshd-gssapi-auth')
'control'
>>> ApplierRunner.resolve('Software/Policies/Mozilla/Firefox')
'firefox'
>>> ApplierRunner.resolve('Software/Unknown/Path')
None
```

| Параметр        | Тип   | Описание |
|-----------------|-------|----------|
| `key_or_prefix` | `str` | Полный путь реестра или префикс. |

**Возвращает:** `str` или `None`

---

#### `run_auto(keys)`

Автоматически определить применитель по первому пути ключа и запустить его.

```python
runner = ApplierRunner(data=my_dict)
name = runner.run_auto([
    'Software/BaseALT/Policies/Control/sshd-gssapi-auth',
])
print(name)  # 'control'
```

| Параметр | Тип         | Описание |
|----------|-------------|----------|
| `keys`   | `list[str]` | Пути ключей реестра для применения. |

**Возвращает:** `str` или `None` --- имя запущенного применителя.

---

#### `list_appliers() -> list[str]`

Возвращает список доступных имён применителей.

```python
>>> ApplierRunner.list_appliers()
['control', 'chromium', 'firefox', 'thunderbird', 'yandex_browser',
 'firewall', 'gsettings', 'kde', 'ntp', 'package', 'polkit', 'systemd']
```

### Карта применителей

| Имя              | Класс                  | Ветка реестра                                              | Доп. аргументы     |
|-----------------|------------------------|------------------------------------------------------------|--------------------|
| `control`        | `control_applier`      | `Software/BaseALT/Policies/Control`                        | ---                |
| `chromium`       | `chromium_applier`     | `Software/Policies/Google/Chrome`                          | `username`         |
| `firefox`        | `firefox_applier`      | `Software/Policies/Mozilla/Firefox`                        | `username`         |
| `thunderbird`    | `thunderbird_applier`  | `Software/Policies/Mozilla/Thunderbird`                    | `username`         |
| `yandex_browser` | `yandex_browser_applier` | `Software/Policies/YandexBrowser`                       | `username`         |
| `firewall`       | `firewall_applier`     | `SOFTWARE\Policies\Microsoft\WindowsFirewall\FirewallRules` | ---              |
| `gsettings`      | `gsettings_applier`    | `Software\BaseALT\Policies\gsettings`                      | `file_cache`       |
| `kde`            | `kde_applier`          | `Software/BaseALT/Policies/KDE`                            | ---                |
| `ntp`            | `ntp_applier`          | `Software\Policies\Microsoft\W32time\Parameters`           | ---              |
| `package`        | `package_applier`      | `Software\BaseALT\Policies\Packages`                       | ---                |
| `polkit`         | `polkit_applier`       | `Software\BaseALT\Policies\Polkit`                         | ---                |
| `systemd`        | `systemd_applier`      | `Software/BaseALT/Policies/SystemdUnits`                   | ---                |

---

## ApplierPluginRunner / PluginRegistration

`gpoa_lib.applier_plugin_runner`

Явный административный запуск встроенных апплаеров и установленных плагинов.
Каталог по умолчанию объединяет встроенные маршруты и доверенные установленные
метаданные; регистрации обработчиков в приложении не нужны. Поведение обычного
`ApplierRunner`, `plugin_manager` и `Plugins`/`PluginsList` не меняется.

Режим `registry-view=profile` относится к обычному `gpoa`, а не к источникам SDK.
SDK включается отдельно через `registry_profile=True`; поведение источников
`data`, `db_name` и `db_path` сохраняется. См.
[описание режима профиля](doc/registry-profile_RU.md).

### Конструкторы

```text
ApplierPluginRunner(db_name=None, uid=None, data=None, force=False,
                     registrations=None, *, db_path=None, registry_profile=False)
PluginRegistration(name, module, branches, contexts=('machine',), file_cache=False,
                   activation_contract='independent', status_factory=None,
                   selection_mode='branch', required_keys=(),
                   execution_phase='after_appliers')
```

- `data` — словарь секций, приоритетнее `db_name`, даже если пустой. Создаваемый
  плагин получает отдельную отфильтрованную копию, включая вложенные значения.
- `db_name` — имя базы в `/etc/dconf/db`. Ошибки чтения не подменяются пустым
  набором; native-типы GVariant сохраняются. Нет fallback на другую базу.
  Экранирование имён dconf в gpupdate снимается до выборки веток и ключей.
  Для пользователя `policy` означает `policy{uid}`, остальные имена, например
  `local`, используются буквально. UID задаёт контекст исполнения, а не
  доказывает происхождение переданного вызывающим словаря.
- `db_path` — именованный абсолютный путь бинарной базы (`str` или `os.PathLike`),
  несовместимый с `db_name` и `data`. Применение, одиночный и batch-status читают
  именно этот файл без суффикса UID. Ошибка чтения не подменяется системной базой
  или пустым набором политик.
- `registry_profile=False` — только явное `True` выбирает эффективный стандартный
  профиль цели вместо `data`, `db_name` или `db_path`. Совмещение, включая пустой
  словарь, ошибочно. Конструктор значения профиля не считывает.
- `uid=None` — машинный контекст с текущими привилегиями, без их повышения.
  Пользовательский контекст требует положительный целый UID, разрешение через
  NSS, заявленную поддержку User и запуск от root либо этого пользователя.
  Отсутствие User-фабрики не приводит к запуску Machine-фабрики.
  Real и effective UID должны совпадать: смешанные идентификаторы отклоняются
  до импорта плагина и вызова фабрики. Ограничение не относится к Machine,
  который сохраняет текущие привилегии вызывающего процесса.
- `registrations=None` — встроенные маршруты и анализ Python-плагинов
  в `/usr/lib/gpoa/plugins`. Явный список задаёт изолированный каталог только
  плагинов; `registrations=[]` означает пустой каталог. Данные политик не задают
  исполняемые маршруты.
- `selection_mode='branch'` — обработчик требует полный настроенный набор своих
  веток; автоматически обнаруженный обработчик отклоняет усечённую выборку.
  `'exact'` допустим только для безопасного точечного применения. Именованные
  legacy-вызовы с явными регистрациями сохраняют прежнюю фильтрацию.
- `required_keys=()` — точные зависимости применения внутри объявленных веток.
  Ключи должны присутствовать в источнике и выборке; SDK не добавляет их молча.
  Read-only проверка не расширяет свою выборку зависимостями применения.
- `execution_phase='after_appliers'` — декларация доверенного кода:
  `'after_appliers'` либо `'before_packages'`. Это не вход политики; она не
  активирует плагин и не предоставляет авторизацию. См.
  [фазы выполнения и требования Packages](PLUGIN_DEVELOPMENT_GUIDE_RU.md#фазы-выполнения-и-предварительные-требования-packages).
- `module` — простое имя entrypoint-файла в `/usr/lib/gpoa/plugins`, а не
  произвольный путь или import-выражение. Загружается только выбранный модуль.
  Методы применения кэшируют модули и Python-зависимости в процессе: после
  обновления пакетов плагинов перезапустите длительно работающее приложение
  применения. `status()` каждый раз использует новый интерпретатор.
- `branches` — разрешённые поддеревья реестра; `contexts` — `machine` и/или
  `user`. При `file_cache=True` кэш создаётся при создании плагина для применения;
  по умолчанию фабрике передаётся `None`.
- `activation_contract='independent'` означает, что зарегистрированный плагин
  не требует адаптации GPO-переключателей. Старые фабрики с
  тремя/четырьмя аргументами сохраняются. Декларация не отключает внутренние
  проверки произвольного плагина. Для адаптированного gated-плагина задайте
  `'context'`: фабрика обязана принять keyword `execution_context` и передать
  **тот же** неизменяемый объект базовому конструктору до вычисления включённости.
  `check()` проверяет сигнатуру, `create()` — передачу контекста до применения.
  Одна сигнатура ещё не доказывает работоспособность создаваемого объекта.
- `status_factory=None` — по умолчанию read-only status capability отсутствует.
  Для opt-in задайте простое имя доверенной фабрики, например
  `'create_status_checker'`, не callable, путь или import-выражение.
  Старые фабрики применения при этом не меняются.

`ApplierPluginRunner.execution_context` всегда описывает explicit-намерение
вызывающего кода. Поддерживающая `execution_context` фабрика получает его;
старые независимые фабрики не требуют изменений. В старую independent-фабрику
с `**kwargs` новый keyword не добавляется без явно объявленного параметра.
Регистрация `'context'` может принять его через `**kwargs`. Обычный GPO plugin manager
по-прежнему использует policy по умолчанию.

### Эффективный профиль dconf как источник

После записи собственного фрагмента backend компилирует выбранную целевую БД.
Цель записи определяется задачами приложения, а не выводится из профиля.
Для применения читается эффективный профиль цели, а не отдельная записанная БД.
Здесь `local` — только пример целевой базы:

```python
from gpoa_lib import ApplierPluginRunner, StorageWriter

target_db = 'local'  # Только пример; базу записи выбирает backend.
StorageWriter(target_db).compile()  # Backend уже записал свой фрагмент.
runner = ApplierPluginRunner(registry_profile=True)
keys = ['Software/BaseALT/Policies/Control/sshd-gssapi-auth']
application = runner.run(keys=keys)  # Применение эффективных значений текущего профиля.
compliance = runner.status(keys=keys)  # Сравнение ОС с текущим профилем.
```

Machine читает `/etc/dconf/profile/system`, User — `/run/dconf/user/<UID>`.
Профили должны существовать. Состав и порядок слоёв задаются текущим профилем
и могут меняться. Приоритеты и locks разрешает native dconf; SDK runner
не создаёт и не переписывает профили, не компилирует базы и не подменяет
ошибку чтением отдельной БД. Наличие нужного слоя обеспечивает backend.
Preferences, GpoPriority, история и метаданные не входят в параметры профиля.
Считываются только параметры реестра под `/Software/` и `/SOFTWARE/`;
необходимы `/usr/bin/dconf` и bindings Gvdb.

Каждый вызов применения читает свежие значения; один batch точных ключей
разделяет единый снимок между всеми обработчиками. Отдельные именованные вызовы
читают разные снимки даже на одном runner. Полные ветки и required keys
проверяются по всему эффективному вводу: соседние ключи не скрываются и не
добавляются в выборку молча. Атомарности с другими writers политик нет.

Status передаёт описание источника, а не заранее прочитанный словарь профиля,
свежему worker. Чтение выполняется после установки целевой identity, в пределах
общего `timeout`, без session bus и компиляции. Без checker профиль не читается.
Сохраняются проверки доверия и лимиты вывода профиля; применение ограничивает
снятие снимка 30 секундами, status также соблюдает обычно меньший общий deadline.
Применение от root отклоняет эффективные пользовательские подмены; User-status
читает с правами целевого пользователя. Поддержка checker/User не расширяется.

Успешное применение эффективного значения не доказывает выполнение исходной
переопределённой меры. Для самой меры используйте отдельный
`ApplierPluginRunner(data=measure_data).status(keys=keys)`. Отчёты не указывают,
какой слой дал значение. Ошибка профиля означает отказ, не fallback источника.

### Обнаружение плагинов по Python-коду

SDK анализирует `*.py` в `/usr/lib/gpoa/plugins` без импорта, вызова фабрик
и конструкторов. Отдельный файл регистрации не нужен. Фабрики связываются
с возвращаемыми классами, читаются литеральные `registry_branches`, а также
прежние `_registry_branch`, `__registry_path` и родственные атрибуты веток.
Для реэкспортов и нестатических связей фабрик можно объявить ветки в модуле.

Необязательные атрибуты класса или модуля описывают реализованные возможности:

```python
registry_branches = ('Software/BaseALT/Policies/Example',)
selection_mode = 'exact'
required_keys = ('Software/BaseALT/Policies/Example/Enabled',)
activation_contract = 'context'
requires_file_cache = False
```

Имя каталога выводится из имени модуля без конечного `_applier`. Контексты
Machine/User следуют непустым фабрикам; общая `create_plugin` по умолчанию
объявляет только Machine, если `contexts` не задан явно. Пустая User-фабрика
не объявляет поддержку User. Отдельная определённая/реэкспортированная
`create_status_checker` включает наблюдение; одного метода `status()` мало.
Необязательный атрибут модуля `status_factory` может назвать другую объявленную
read-only фабрику. Декларация `exact` не делает небезопасный writer точечным.

Анализируется до 256 Python-модулей по 1 MiB. Каталог и модули должны принадлежать
root или вызывающему пользователю, не быть symlink или group/world-writable.
Неверные, динамические и неоднозначные описания исключаются с диагностикой
`discovery_errors()`. Конфликт маршрутов вызывает `ValueError`: выбора первого
совпадения и таблицы имён внешних плагинов нет. Внешний `dm_applier` заменяет
встроенный DM-fallback. После изменения установленных исходников создайте новый
runner: экземпляр хранит снимок каталога.

`list_handlers(detailed=True)` возвращает отдельные описания: `name`, `kind`,
`module`, `branches`, `contexts`, `factories`, `entities`, `selection_mode`,
`required_keys`, `application_supported`, `status_factory`, `execution_phase`.
Это сведения об объявленных entrypoint, а не доказательство успеха операции
во время выполнения.

### Методы

| Метод | Результат |
|-------|-----------|
| `list_plugins()` | Имена регистраций без проверки установки и импорта модулей. |
| `list_handlers(detailed=False)` | Имена либо отдельные описания веток, сущностей и фабрик при `detailed=True`. |
| `discovery_errors()` | Диагностика установленных модулей, исключённых из автоматической маршрутизации. |
| `resolve(key_or_prefix)` | Имя либо `None`; неоднозначность вызывает `ValueError`. |
| `check(plugin_name, registry_path=None, keys=None)` | `Result`: маршрутизация, контекст, наличие и сигнатура фабрики. Не читает политики, не создаёт объект и не вызывает обработчик, но импортирует доверенный код. |
| `create(plugin_name, registry_path=None, keys=None)` | `Result` с одним `plugin`/`FrontendPlugin`; конструктор выполняется, это не dry-run. |
| `run(plugin_name=None, registry_path=None, keys=None, *, progress=None)` | С именем: `Result` с `ApplierResult`. Без имени: batch точных ключей с `BatchApplyResult`. Необязательный синхронный callback получает `ProgressEvent`. |
| `status(plugin_name=None, registry_path=None, keys=None, *, timeout=5.0)` | Непосредственно `PluginStatusResult`; без имени проверяется весь выбранный набор разных обработчиков. |

Пути принимают начальный `/`, обратные слеши и сопоставление без учёта регистра;
учитываются границы компонентов. Сами значения не нормализуются.
`ApplierPluginRunner.resolve(key)` использует установленный каталог без импорта
обработчиков, `runner.resolve(key)` — снимок каталога данного экземпляра.
Встроенные маршруты пока поддерживают Machine; неподдерживаемый User-запрос
не запускает Machine-writer. Unified-маршрут `package` явно отключён в каталоге
и возвращает `not_implemented`. Самостоятельный package-applier уже использует
переданный storage и отправляет вычисленный план, но это не включает данный
unified-маршрут.
`keys` — непустой list/tuple **точных путей значений**. Отсутствующие, повторные
и посторонние ключи отклоняются до конструктора; `keys=[]` не означает «всё».
Без `keys` выбираются все настроенные значения зарегистрированных веток, но не
вся база. Зависимые ключи должны присутствовать в регистрации и выборке:
runner не восстанавливает данные, ранее отфильтрованные вызывающим.

`registry_path` заменяет **полную ветку**, а не префикс перед именем плагина.
Для замены фабрика должна поддерживать аргумент `registry_path`. Старые фабрики
с тремя аргументами поддерживаются для их зарегистрированных веток.
Выбирается фабрика Machine/User; общая `create_plugin` используется только при
отсутствии соответствующей функции. Возврат `None` — отказ, не повод менять
контекст исполнения.

### Поддержка применения и проверки состояния

Это встроенные Machine-маршруты `ApplierPluginRunner`, а не полный набор модулей
обычного `gpoa`. Для применения по-прежнему нужны корректные входные данные,
установленные зависимости и достаточные привилегии.

Маршрут `polkit` использует [отдельные API-имена](#имена-выходных-файлов-polkit),
включая key-batch, и не пишет в штатные файлы ГП.

| Обработчик | Применение `run()` | Проверка без применения `status()` |
|------------|-------------------|-----------------------------------|
| `control` | Да | Да |
| `systemd` | Да | Нет |
| `ntp` | Да | Нет |
| `firewall` | Да | Нет |
| `chromium` | Да | Нет |
| `firefox` | Да | Нет |
| `thunderbird` | Да | Нет |
| `yandex_browser` | Да | Нет |
| `kde` | Да | Нет |
| `polkit` | Да | Нет |
| `gsettings` | Да | Нет |
| `dm` | Да | Нет |
| `certificates` | Да | Да |
| `package` | Нет | Нет |

Для корректного status-запроса известный маршрут без checker возвращает
`not_implemented`, неизвестный маршрут — `error`. Для LAPS и `GPUpdate/Force`
встроенных SDK-маршрутов нет. Применитель LAPS доступен в обычном `gpoa`;
`Force` управляет обработкой политик, а не отдельной настройкой состояния ОС.
Чтение значения через `StorageAdapter` не подтверждает его применение.

Установленные плагины могут добавлять возможности. Текущий каталог доступен
через `list_handlers(detailed=True)`; объявленный entrypoint не гарантирует успеха.

Встроенный маршрут `certificates` работает только в Machine-контексте и требует
полной выборки веток CA. Явный запуск передаёт контекст SDK; обычное применение
GPO использует общие флаги плагинов: `Plugins=1` включает его без списка,
а список `PluginsList`, если он задан, должен содержать `CertificatesApplier`.
Пустой список или `--noplugins` отключает выполнение. Как и для других плагинов,
значение `PluginsList` не списочного типа не ограничивает выполнение.
См. [политику CA и переход](doc/certificates.ru.md). Прежний внешний модуль
`certificates_applier` не переопределяет встроенный маршрут.

### Применение набора ключей

```python
runner = ApplierPluginRunner(db_name='local')
result = runner.run(keys=selected_keys)
print(result.data.to_dict())  # Доступен и при ложном bool(result).
```

SDK определяет маршруты и проверяет единый снимок источника до создания
обработчиков. Неизвестные/неоднозначные маршруты, неподдерживаемый контекст,
отсутствующие значения и зависимости отменяют preflight без запуска обработчиков.
Обработчики целых веток требуют все настроенные ключи своих веток; выборка
молча не расширяется. После preflight каждый обработчик запускается один раз,
best-effort, без повторов и автоматического отката.

`Result.data` — `BatchApplyResult`: `keys`, `routes`, `errors` и упорядоченные
`results` (`HandlerApplyResult`: `name`, `keys`, исходный `result`). `status`:
`applied`, `partial`, `failed`, `skipped` или `not_implemented`; только полное
подтверждённое применение считается успехом. Item-идентификаторы могут обозначать
файлы или службы, не registry-ключи. Маршрутизация не создаёт доказательств
применения каждого ключа и не является свежей проверкой соответствия.

### Необязательный прогресс SDK

`runner.run(..., progress=callback)` вызывает синхронный `callback(event)` только
для текущего вызова. Keyword необязателен; при `None` наблюдатель и ID операции
не создаются. Чтение источника, активация, порядок, retry, типы результатов
и truthiness не меняются. Параметра нет у `status()`, `create()`, старого
`ApplierRunner` и обычного исполнения `gpoa`/`gpupdate`.

`ProgressEvent` экспортируется из `gpoa_lib`. Объект неизменяемый, `to_dict()`
возвращает отдельный словарь простых значений:

| Поле | Значение |
|------|----------|
| `schema_version` | `1`. |
| `operation_id`, `sequence` | Один ID на наблюдаемый вызов; нумерация с 1. |
| `kind` | `operation_started`, `plan_ready`, `handler_started`, `handler_finished`, `operation_finished`. |
| `handler` | Каноническое имя каталога либо `None` для события всей операции. |
| `completed`, `total`, `unit` | Завершённые попытки обработки, известное общее число либо `None` и `'handlers'`. |
| `ok`, `status` | При завершении: `Result.ok` и стандартный статус отчёта; иначе `None`. Неизвестный статус отчёта заменяется на `None`. |

В batch `plan_ready` следует за успешным прежним preflight и однократным чтением
источника. Далее у каждого обработчика одна пара start/finish; дочерние runner
не создают вложенных событий операции. Ошибка маршрутизации/preflight в batch
даёт только start/finish операции, без выдуманных завершённых обработчиков.

Именованный вызов не даёт `plan_ready`; total равен 1 с начала обработки
известного поддерживаемого маршрута. Его пара start/finish включает отбор значений
и создание объекта, не доказывая запуск команды ОС. Поэтому отсутствующее
выбранное значение завершает одну неуспешную попытку (`completed=1`) ещё до
конструктора. Неизвестный маршрут или неподдерживаемый встроенный обработчик
дают только события операции.

Неудачная, частичная и пропущенная попытки также увеличивают `completed`.
Завершение не означает соответствие или успех: даже `status='applied'` недостаточен
без `ok=True`. Главный источник результата — исходный отчёт, а не поток событий.
События не содержат значений политик, подробностей items, текста исключений
и ссылок на изменяемые результаты. Проценты, переводы и FD 3/D-Bus остаются
вызывающему коду; глобального reporter, переменной окружения или dispatcher нет.

Callback — быстрый неблокирующий доверенный код, который не меняет runner
и не применяет политики рекурсивно. Он работает в процессе/потоке вызывающего
SDK, не в User-worker. Возвращаемое значение не отменяет применение. Обычная
ошибка callback, включая `SystemExit`, отключает наблюдение до конца этого вызова;
применение продолжается с реальным результатом. Возможна только общая DEBUG
диагностика без текста callback/исключения. `KeyboardInterrupt` распространяется;
нет фиктивного успешного завершения при отмене и гарантии доставки после ошибки
наблюдателя или завершения процесса.

Невызываемый или асинхронный callback даёт `TypeError` до исполнения.
Если синхронная обёртка возвращает асинхронную работу, наблюдение отключается;
coroutine закрывается, не выполняется через await. SDK не создаёт event loop,
поток или очередь и не может принудительно ограничить зависший callback по времени.
Транспортный адаптер должен быть неблокирующим. См.
[пример прогресса](EXAMPLES.md#sdk-application-progress).

### Граница интеграции с SecurityService

Протокол `resolve(key)` -> `ApplierPluginRunner(db_name='local')` -> `run(name)`
из [SecurityService dev](https://altlinux.space/alterator/alterator-backend-security/src/branch/dev/backend/security_backend/service/service.py)
поддерживается для встроенных апплаеров и плагинов. Старый импорт можно заменить:

```python
from gpoa_lib.applier_plugin_runner import ApplierPluginRunner as ApplierRunner
```

Это сохраняет вызовы потребителя, но не исправляет его собственную логику.
Проверенный `dev@dccda0b2` вызывает `run(name)` без списка ключей: выбираются
настроенные ветки обработчика, включая соседние dconf-фрагменты. Его status-методы
остаются заглушками. Ранний `if not result` считает `partial` ошибкой исполнения
до разбора сохранённого `ApplierResult`; SDK не меняет bool-семантику ради обхода.
Запись фрагмента, обработка ошибок компиляции и response-коды принадлежат
потребителю. Новый код должен использовать `run(keys=...)` и отдельный
`status(keys=...)` с ожидаемыми значениями из `data=` либо выбранной compiled-БД.

### Проверка соответствия без применения

`runner.status(keys=selected_keys)` определяет checker для каждого точного ключа.
Один свежий worker читает единый снимок ожидаемых данных под целевой identity,
затем вызывает объявленные checker. Timeout и лимиты вывода/отчёта относятся
ко всему batch, не отдельно к каждому обработчику. При timeout или отказе worker
известная выборка получает `error`, а не неполный успешный отчёт.

Результат содержит все выбранные ключи в исходном порядке и ограниченные
`metadata['routes']`, `metadata['handlers']`. Неподдерживаемая проверка остаётся
`not_implemented`, неизвестный маршрут и отсутствующие/неверные наблюдения —
`error`; такие ключи не исключаются из знаменателя. Остальные ключи проверяются
и при неизвестном маршруте одного из них. Без capability источник не читается
и не сериализуется. Ограничения точечного применения не запрещают read-only
проверку части ветки. Наблюдения свежие, но не являются атомарным снимком всей ОС.

Для встроенного `control` есть read-only checker: запрашиваются список состояний
и текущее состояние facility. Числовое ожидание трактуется как индекс, аналогично
применению; команда изменения не вызывается. Неверные назначения, недоступные
запросы и неизвестное наблюдаемое состояние дают `error`. У машинного маршрута
`certificates` также есть checker: он сравнивает локальное системное доверие CA
и сохранённое состояние управления с выбранной политикой. Это не проверка
доступности репозитория или актуальности индексов APT. Остальные встроенные
маршруты без checker возвращают `not_implemented`; явно выбранные ключи
сохраняются в отчёте как неподдерживаемые наблюдения.

Вызывайте `runner.status(...)` напрямую, **без** предварительного `check()`/`create()`:
это API применения, способные импортировать/создавать stateful appliers. Status
не использует их, фабрики применения, `apply()`, `run()` и историю применения.
`force` не влияет на наблюдения. Без `status_factory` корректный запрос возвращает
`not_implemented` до чтения/сериализации источника, импорта выбранного модуля,
конструктора и создания кэша. Fallback на legacy-фабрику отсутствует.

Opt-in entrypoint реализует:

```python
def create_status_checker(data, *, username=None, registry_path=None,
                          execution_context=None):
    ...  # Вернуть plugin/FrontendPlugin с тем же переданным execution_context.
```

Фабрика обязана передать тот же контекст базовому конструктору и оставить
`file_cache=None`, даже если регистрация запрашивает кэш для применения.
Импорты, фабрика, конструктор и `status()` должны быть read-only: без записи
управляемых файлов, компиляции storage, кэша, нового session bus или dconf service.
Это контракт **доверенного исполняемого кода**, не OS-sandbox и не фильтр записей.
Он не делает произвольные старые конструкторы безопасными. Reference checker
`gpoa_lib.status_example` подключается только явно и наблюдает метаданные файлов,
не содержимое, ACL, runtime служб или состояние после перезагрузки. Он не
реализует все меры безопасности и не добавляет status существующим production-плагинам.

Каждый вызов использует новый Python-интерпретатор (`-I -B`). Для User настройка
идентичности выполняется внутри worker до импорта SDK/checker, чтения источника
и вызова фабрики. Root устанавливает целевой UID, основной GID и дополнительные
группы; same-user сохраняет свои группы. Оба используют имя и HOME из NSS.
Machine сохраняет текущую идентичность вызывающего без повышения привилегий.
Status не использует `with_privileges()` и не запускает D-Bus session.

При `db_path` User-status открывает файл только после настройки идентичности,
без предварительного чтения от root. Пользователю нужен доступ на чтение файла
и проход по родительским каталогам, в том числе по временному каталогу.

Общий deadline по умолчанию — **5 секунд**; `timeout` должен быть положительным
конечным числом. Он охватывает источник/identity/import/конструктор/проверку/сбор
отчёта, а не выдаётся заново каждой фазе. Дополнительный бюджет cleanup — 0,25 секунды.
Останавливается только собственный worker/process group; worker собирается
при успехе, ошибке и отмене. Framed IPC не ждёт EOF pipe, удерживаемого потомками.
Управление процессами не гарантирует прерывание kernel I/O и не удерживает код,
который намеренно вышел из process group.

JSON-кадры request, selection-control и report независимо ограничены 1 МиБ,
глубиной 32 и числовыми литералами в 4300 символов (плюс необязательный знак).
Данные политик должны использовать точные JSON-типы, описанные выше;
неподдерживаемые/неконечные значения дают ошибку, а не преобразуются в строки.
Stdout/stderr worker имеют общий бюджет 64 КиБ; их содержимое отбрасывается,
а не возвращается в диагностике. Ошибки SDK не содержат произвольный текст
исключений. Факты checker по-прежнему требуют проверки конфиденциальности:
валидация схемы не очищает их от секретов.

Выборка использует тот же явный источник, native-типы dconf и точные ключи,
без fallback при ошибке чтения или пустых данных вызывающего. Каждый выбранный
ключ должен быть учтён; имя отчёта берётся из доверенной регистрации. Ошибки после
выборки сохраняют поключевые errors; ранние ошибки источника/identity могут не
иметь items. `KeyboardInterrupt` передаётся после cleanup, не становится вердиктом.
Правила агрегации и bool приведены в разделе моделей status.

### Статусы и доверие

При именованном `run(name, ...)` в `Result.data` находится `ApplierResult`.
`result.ok` истинно только для `status == 'applied'`, без ошибки и failed/skipped
items. `partial`, `failed`, `not_implemented`, `skipped` и старые ответы bool/None
не подтверждают применение. Отрицательный структурированный отчёт сохраняется;
ошибки загрузки, чтения, создания и исполнения возвращаются как failed result.

При `run(keys=...)` в `Result.data` находится `BatchApplyResult`, в том числе при
отказе preflight. Для успеха нужны полная маршрутизация ключей и успешные отчёты
всех обработчиков. Ошибки preflight находятся в `errors`, исходные результаты
обработчиков, включая отрицательные `ApplierResult`, — в `results`.
Batch-результат не является одним `ApplierResult`; `bool(batch_report)` истинно
только при `batch_report.status == 'applied'`.

Проверяется отчёт плагина, а не соответствие ОС нормативным требованиям.
Плагин — доверенный исполняемый код, а не sandbox. Автоматических повторов,
транзакции, отката и запуска другого применителя после отказа нет: часть
изменений к моменту ошибки уже могла произойти.

### Пример

```python
from gpoa_lib import ApplierPluginRunner, PluginRegistration

branch = 'Software/Example/Settings'
registration = PluginRegistration('example', 'example_applier', (branch,))
key = branch + '/Setting'
runner = ApplierPluginRunner(db_name='local', registrations=[registration])
name = runner.resolve(key)
if name is None:
    raise ValueError('Нет зарегистрированного плагина')
checked = runner.check(name, keys=[key])
if not checked:
    raise RuntimeError(checked.error)
result = runner.run(name, keys=[key])
if not result:
    raise RuntimeError(result.error)
```

Имена приведены для примера: используйте реальный entrypoint установленного
плагина и его контракт входных данных. Передаётся только выбранный параметр.
Runner не реализует отсутствующие обработчики: они могут вернуть `not_implemented`.
Backend должен проверить маршрутизацию всех выбранных мер **до** записи и
компиляции фрагментов, затем передавать каждому плагину точные ключи этих мер.

---

## plugin

`gpoa_lib.plugin.plugin.plugin`

Абстрактный базовый класс для всех плагинов (встроенных и внешних).
Предоставляет `apply()`, `apply_user()`, необязательный `status()`, `get_dict_registry()` и
структурированное журналирование.

### Конструктор

```text
plugin(dict_dconf_db=None, username=None, fs_file_cache=None, registry_path=None,
       *, execution_context=None)
```

| Параметр         | Тип    | Описание |
|------------------|--------|----------|
| `dict_dconf_db`  | `dict` | Данные политик (обычно из `StorageAdapter.get_dict()` или `plugin_manager`). |
| `username`       | `str`  | Имя пользователя для плагинов пользовательского контекста. |
| `fs_file_cache`  | object | Экземпляр файлового кэша. |
| `registry_path`  | `str`  | Пользовательский префикс пути реестра для этого плагина. |

### Методы

#### `apply(**kwargs)` *(final)*

Применить плагин с текущими привилегиями.  Вызывает `self.run(**kwargs)`.

#### `apply_user(username, **kwargs)` *(final)*

Применить плагин с привилегиями пользователя через `with_privileges()`.

| Параметр   | Тип   | Описание |
|------------|-------|----------|
| `username` | `str` | Пользователь, от имени которого выполняется запуск. |

**Возвращает:** результат `run()` при успехе, `False` при неудаче.

#### `status()` *(необязательный, переопределяемый)*

Переопределяйте публичный `status()` и возвращайте `PluginStatusResult` по
свежим наблюдениям. По умолчанию возвращается `not_implemented`; `run()` остаётся
абстрактным, старые run-only подклассы остаются допустимыми. Применение и
`check()` не являются вердиктами соответствия.

Валидация, отделение отчёта, безопасная обработка исключений, User identity,
общий deadline и проверка покрытия выполняются `ApplierPluginRunner.status()`.
Прямой вызов метода существующего объекта этих гарантий не предоставляет.

#### `get_dict_registry(prefix='')` *(final)*

Получить одну секцию по точному ключу словаря, а не рекурсивное поддерево.

| Параметр | Тип   | Описание |
|----------|-------|----------|
| `prefix` | `str` | Точное имя секции. По умолчанию `''`; вернётся `{}`, если такой секции нет во входе. |

**Возвращает:** `dict`

Полный словарь секций доступен как `self.dict_dconf_db`. Метод не нормализует
регистр или разделители в именах секций.

#### `run(**kwargs)` *(abstract)*

Основная логика плагина.  **Должна** быть переопределена в подклассах.

#### `_init_plugin_log(message_dict=None, locale_dir=None, domain=None)`

Инициализировать журнализатор плагина.

| Параметр       | Тип    | Описание |
|----------------|--------|----------|
| `message_dict` | `dict` | Соответствие кодов сообщений строкам форматирования. |
| `locale_dir`   | `str`  | Путь к каталогу локализации. |
| `domain`       | `str`  | Домен gettext. |

#### `log(message_code, data=None)`

Записать сообщение в журнал.  Использует журнализатор плагина, если
инициализирован, иначе --- глобальный `log()`.

| Параметр       | Тип    | Описание |
|----------------|--------|----------|
| `message_code` | `str`  | Код, например `'W1'`, `'E2'`, `'D134'`. |
| `data`         | `dict` | Контекстные данные для сообщения. |

### Атрибуты

| Атрибут          | Тип   | Описание |
|------------------|-------|----------|
| `dict_dconf_db`  | `dict` | Данные политик. |
| `file_cache`     | object | Файловый кэш. |
| `username`       | `str`  | Имя пользователя. |
| `_registry_path` | `str` или `None` | Пользовательский префикс пути реестра. |
| `plugin_name`    | `str`  | Имя класса (устанавливается автоматически). |

---

## FrontendPlugin

`gpoa_lib.plugin.plugin_base.FrontendPlugin`

Базовый класс для внешних плагинов.  Наследуется от `plugin`.

Создайте подкласс, реализуйте `run()` и установите модуль в
`/usr/lib/gpoa/plugins/`.  Менеджер плагинов обнаружит и загрузит его
автоматически.

### Конструктор

```text
FrontendPlugin(dict_dconf_db=None, username=None, fs_file_cache=None, registry_path=None,
               *, execution_context=None)
```

### Абстрактные методы

#### `run(**kwargs)`

Основная логика плагина. **Должна** быть переопределена. Возвращайте
`ApplierResult`, чтобы standalone runner и менеджер плагинов могли учитывать
результат. Standalone runner не считает `bool` или `None` успешным применением.

### Пример

```python
from gpoa_lib import ApplierResult, FrontendPlugin

class MyPlugin(FrontendPlugin):
    registry_branches = ('Software/MyOrg/Policies',)

    def run(self, **kwargs):
        data = self.get_dict_registry(self.registry_branches[0])
        for key, value in data.items():
            self.log('D1', {'key': key, 'value': value})
        # Шаблон только выводит входные данные, но не применяет политику.
        return ApplierResult.not_implemented(self.plugin_name)

def create_machine_applier(dict_dconf_db, username, file_cache):
    return MyPlugin(dict_dconf_db, username, file_cache)

def create_user_applier(dict_dconf_db, username, file_cache):
    return MyPlugin(dict_dconf_db, username, file_cache)
```

---

## applier_frontend

`gpoa_lib.frontend.applier_frontend.applier_frontend`

Абстрактный базовый класс для аплаеров политик.  Все аплаеры наследуют от
этого ABC и должны реализовать `apply()`.

```python
class applier_frontend(ABC):
    def __init__(self, regobj):
        pass
    @abstractmethod
    def apply(self, **kwargs):
        raise NotImplementedError
```

| Параметр | Тип       | Описание |
|----------|-----------|----------|
| `regobj` | `Dconf_registry` | Объект хранилища реестра. |

### Вспомогательные функции (уровень модуля)

```text
check_experimental_enabled(storage)    -> bool
check_windows_mapping_enabled(storage) -> bool
check_module_enabled(storage, module_name)     -> Optional[bool]
check_enabled(storage, module_name, is_experimental, *, execution_context=None) -> bool
```

Эти функции проверяют флаги реестра в `Software/BaseALT/Policies/GPUpdate`,
чтобы определить, должен ли модуль аплаера запускаться. `check_enabled()`
обходит переключатели модуля/experimental в explicit-контексте; остальные
функции продолжают читать флаги политики. Это не авторизация операции и не
валидация её входных данных.

---

## DualContextApplier

`gpoa_lib.frontend.applier_frontend.DualContextApplier`

Промежуточный базовый класс для применителей, которым требуются отдельные фазы
выполнения в контексте администратора и пользователя.  Наследуется от
`applier_frontend`.

Используйте этот класс, когда применитель выполняет разную логику в зависимости
от того, запущен ли он с привилегиями root (контекст администратора) или со
сброшенными привилегиями пользователя (пользовательский контекст).

### Методы

| Метод | Описание |
|-------|----------|
| `admin_context_apply()` | Переопределить для реализации применения политик с привилегиями администратора. По умолчанию: `pass`. |
| `user_context_apply()` | Переопределить для реализации применения политик в пользовательском контексте. По умолчанию: `pass`. |
| `apply()` | Вызывает `admin_context_apply()`. **Не** переопределять в подклассах. |

### Пример использования

```python
from gpoa_lib import DualContextApplier

class my_applier_user(DualContextApplier):
    def __init__(self, storage, username):
        self.storage = storage
        self.username = username

    def admin_context_apply(self):
        # выполняется от имени root
        pass

    def user_context_apply(self):
        # выполняется с привилегиями пользователя
        pass
```

---

## plugin_manager

`gpoa_lib.plugin.plugin_manager.plugin_manager`

Внутренний класс, который обнаруживает, загружает и запускает встроенные и
внешние плагины одной фазы. Стандартный путь внешних плагинов —
`/usr/lib/gpoa/plugins/`. Внешним потребителям рекомендуется `ApplierPluginRunner`.

### Конструктор

```text
plugin_manager(is_machine, username, *, registry_view=None,
               phase='after_appliers', plugin_dirs=None, plugins_disabled=False)
```

| Параметр     | Тип    | Описание |
|-------------|--------|----------|
| `is_machine` | `bool` | `True` для машинного контекста, `False` для пользовательского. |
| `username`   | `str`  | Имя целевого пользователя. |
| `registry_view` | объект или `None` | Выбранный снимок CLI registry-view; при `None` используется прежний путь policy-базы. |
| `phase` | `str` | Только `'after_appliers'` (по умолчанию) либо `'before_packages'`; загружаются плагины одной фазы, не обеих. |
| `plugin_dirs` | iterable путей или `None` | Доверенные каталоги внешних плагинов; по умолчанию `/usr/lib/gpoa/plugins/`. Встроенные маршруты обрабатываются отдельно. |
| `plugins_disabled` | `bool` | Запретить выполнение плагинов независимо от переключателей активации в политике. |

Обычный контроллер запускает отдельный manager с `phase='before_packages'`
перед Packages, а позже — manager `after_appliers`. Один вызов конструктора
по умолчанию не выполняет ранние плагины, например Certificates.

Без `PluginsList` косвенные и реэкспортированные ранние фабрики выполняются по
объявлениям модуля, даже без статически определяемого имени класса. При непустом
списке классов неоднозначная фабрика завершает раннюю фазу ошибкой до импорта;
пустой список отключает внешние ранние плагины. См.
[контракт ранних фабрик](PLUGIN_DEVELOPMENT_GUIDE_RU.md#фазы-выполнения-и-предварительные-требования-packages).

### Методы

#### `run()`

Выполнить плагины выбранной фазы. Использует `apply()` для машинного
контекста, `apply_user()` --- для пользовательского.

Структурированные результаты накапливаются в `self.results` как
`list[ApplierResult]`. Ранняя фаза требует такие результаты и повторно тем же
manager не выполняется. После `run()` свойство `packages_ready` показывает,
разрешают ли ранние результаты запуск Packages для этой цели. Отсутствующие или
отключённые плагины не добавляют зависимостей; Machine-only плагины не применяются
и автоматически не проверяются в User-проходе. Это готовность конфигурации,
не доказательство доступности репозитория или актуальности индексов APT.

#### `load_plugins()`

Обнаружить и создать включённые встроенные/внешние плагины выбранной фазы.

**Возвращает:** `list[plugin]`

#### `get_plugin(name)`

Получить загруженный экземпляр плагина по имени.

| Параметр | Тип   | Описание |
|----------|-------|----------|
| `name`   | `str` | Ия класса плагина. |

**Возвращает:** экземпляр `plugin` или `None`.

---

## Dconf_registry

`gpoa_lib.storage.dconf_registry.Dconf_registry`

Низкоуровневый доступ к реестру dconf.  Использует состояние на уровне
**класса** (общее для всех экземпляров).  Этот класс используется внутри
полного стека gpupdate.  Внешним потребителям рекомендуется использовать
`StorageAdapter`.

### Основные методы класса

| Метод | Описание |
|-------|----------|
| `get_key_value(key)` | Прочитать один ключ через `dconf read`, с fallback на бинарную базу `_dconf_db` при отсутствии D-Bus. |
| `get_key_values(keys)` | Прочитать несколько ключей. |
| `get_matching_keys(path)` | Рекурсивно вывести список ключей под путём dconf. |
| `get_dictionary_from_dconf_file_db(uid=None, path_bin=None, save_dconf_db=False)` | Прочитать бинарную базу GVdb в словарь. |
| `dconf_update(uid=None, db_name=None, strict=False, *, db_path=None)` | Компилирует только `db_path` из `<db_path>.d/` либо использует прежние правила базы по имени/policy. `db_path` и `db_name` несовместимы. `strict=True` передаёт ошибки компилятора вызывающему. |
| `filter_entries(startswith, registry_dict=None)` | Фильтровать глобальный словарь реестра по префиксу. |
| `apply_template(uid)` | Записать профиль dconf для пользователя. |
| `set_info(key, data)` | Сохранить метаданные. |
| `get_info(key)` | Получить метаданные. |

### Основные атрибуты класса

| Атрибут | Описание |
|---------|----------|
| `global_registry_dict` | Объединённый реестр из всех GPT. |
| `_dconf_db` | Необработанный словарь базы dconf. |
| `_username` | Текущее имя пользователя. |
| `_uid` | Текущий UID. |
| `_envprofile` | Профиль окружения (`'system'` или пользователь). |

---

## GppStateManager

`gpoa_lib.storage.gpp_state.GppStateManager`

Управляет жизненным циклом элементов GPP между запусками gpupdate:
`applyOnce`, `removePolicy` и очистка при отвязке GPO.

### Конструктор

```python
GppStateManager(username=None)
```

| Параметр  | Тип            | Описание |
|-----------|----------------|----------|
| `username` | `str` или `None` | Ия пользователя; `None` или `'Machine'` для машинного контекста. |

### Методы

#### `get_previous(element_type)`

Получить ранее применённые элементы для заданного типа.

| Параметр       | Тип   | Описание |
|----------------|-------|----------|
| `element_type` | `str` | Ия типа элемента (напр. `'Files'`, `'Shortcuts'`). |

**Возвращает:** `list[dict]`

---

#### `find_removed(element_type, current)`

Найти элементы, удалённые с момента последнего запуска.

| Параметр       | Тип         | Описание |
|----------------|-------------|----------|
| `element_type` | `str`       | Ия типа элемента. |
| `current`      | `list[dict]` | Текущий список элементов. |

**Возвращает:** `list[dict]`

---

#### `should_skip(element, element_type)`

Проверить, был ли элемент с `applyOnce` уже применён.

| Параметр       | Тип   | Описание |
|----------------|-------|----------|
| `element`      | `dict` | Словарь элемента (должен содержать `uid` и `apply_once`). |
| `element_type` | `str`  | Ия типа элемента. |

**Возвращает:** `bool` --- `True` означает, что элемент следует пропустить.

---

#### `mark_applied(element, element_type, element_obj=None)`

Пометить элемент как применённый (сохраняется метка времени).

| Параметр       | Тип    | Описание |
|----------------|--------|----------|
| `element`      | `dict` | Словарь элемента. |
| `element_type` | `str`  | Ия типа элемента. |
| `element_obj`  | object | Исходный объект элемента для установки `.applied`. |

---

#### `cleanup_removed(element_type, current, handler, *, allow_bypass_errors=True)`

Найти и очистить удалённые элементы с помощью предоставленного обработчика.

| Параметр       | Тип         | Описание |
|----------------|-------------|----------|
| `element_type` | `str`       | Ия типа элемента. |
| `current`      | `list[dict]` | Текущий список элементов. |
| `handler`      | `callable`  | `handler(element_dict, username)` выполняет очистку. |
| `allow_bypass_errors` | `bool` | Может ли `bypass_errors` элемента подавлять исключения очистки; по умолчанию `True`. Применители Files/INI/Folders передают `False`, чтобы ошибки доходили до frontend. |

### Функции модульного уровня

| Функция | Описание |
|---------|----------|
| `get_previous_elements(element_type, username=None)` | Получить предыдущие элементы из dconf. |
| `find_removed_elements(current_elements, previous_elements, key_field='uid')` | Сравнить текущие и предыдущие элементы. |
| `find_gpo_removed_elements(current_gpos, previous_elements)` | Найти элементы из отвязанных GPO. |
| `is_element_applied(element, element_type, username=None)` | Проверить статус applyOnce. |
| `mark_element_applied(element, element_type, username=None, element_obj=None)` | Пометить как применённый. |
| `get_current_gpo_guids()` | Получить текущие привязанные GUID GPO. |
| `cleanup_file(element, username=None)` | Удалить развёрнутый файл. |
| `cleanup_shortcut(element, username=None)` | Удалить файл .desktop. |
| `cleanup_folder(element, username=None)` | Удалить развёрнутую папку. |
| `cleanup_envvar(element, username=None)` | Удалить переменную окружения. |
| `cleanup_inifile(element, username=None)` | Удалить настройку INI. |

### Соответствие типов элементов

| Ия класса       | Имя в хранилище       |
|-----------------|----------------------|
| `inifile`       | `Inifiles`           |
| `fileentry`     | `Files`              |
| `folderentry`   | `Folders`            |
| `shortcut`      | `Shortcuts`          |
| `drivemap`      | `Drives`             |
| `envvar`        | `Environmentvariables` |
| `networkshare`  | `Networkshares`      |
| `printer`       | `Printers`           |
| `service`       | `Services`           |

---

## DynamicAttributes / RegistryKeyMetadata

`gpoa_lib.storage.dynamic_attributes`

### DynamicAttributes

Универсальный контейнер атрибутов, хранящий произвольные пары ключ-значение и
санитизирующий строковые значения (заменяет кавычки на символы двойного штриха).

```python
attr = DynamicAttributes(name='test', value=42)
attr.items()   # возвращает пары (ключ, значение)
dict(attr)     # преобразовать в словарь
```

#### Конструктор

```python
DynamicAttributes(**kwargs)
```

#### Методы

| Метод | Описание |
|-------|----------|
| `items()` | Итерация пар `(ключ, значение)`; `filters` всегда последним. |
| `get_original_value(key)` | Получить значение с восстановлением кавычек. |

---

### RegistryKeyMetadata

Подкласс `DynamicAttributes`, хранящий метаданные о ключе реестра.

```python
meta = RegistryKeyMetadata(
    policy_name='ControlPolicy',
    type='string',
    is_list=False,
    mod_previous_value=None,
)
```

#### Конструктор

```python
RegistryKeyMetadata(policy_name, type, is_list=None, mod_previous_value=None)
```

| Параметр             | Тип   | Описание |
|----------------------|-------|----------|
| `policy_name`        | `str` | Ия политики. |
| `type`               | `str` | Тип значения (`'string'`, `'int'` и т.д.). |
| `is_list`            | `bool` или `None` | Является ли значение списком. |
| `mod_previous_value` | any   | Модификатор предыдущего значения. |

#### Атрибуты

| Атрибут | Описание |
|---------|----------|
| `policy_name` | Ия политики. |
| `type` | Тип значения. |
| `reloaded_with_policy_key` | Изначально `None`. |
| `is_list` | Флаг списка. |
| `mod_previous_value` | Модификатор. |

---

## Типы данных

### PregDconf

`gpoa_lib.storage.dconf_registry.PregDconf`

Представляет одну запись реестра, извлечённую из dconf.

```python
PregDconf(keyname, valuename, type_preg, data)
```

| Атрибут    | Тип   | Описание |
|------------|-------|----------|
| `keyname`  | `str` | Путь ключа реестра (без имени значения). |
| `valuename` | `str` | Ия значения. |
| `hive_key` | `str` | `keyname + '/' + valuename` (генерируется автоматически). |
| `type`     | `int` | Константа типа PREG. |
| `data`     | any   | Фактическое значение. |

### gplist

`gpoa_lib.storage.dconf_registry.gplist`

Подкласс `list` с двумя вспомогательными методами:

| Метод | Описание |
|-------|----------|
| `first()` | Вернуть первый элемент или `None`. |
| `count()` | Вернуть `len(self)`. |

---

## Фильтры

`gpoa_lib.util.check_filters`

Класс `FilterChecker` оценивает фильтры таргетинга GPO.  Все методы проверки ---
`@staticmethod` или `@classmethod` и принимают `(filter_obj, username=None)`.

### FilterChecker

```python
from gpoa_lib.util.check_filters import FilterChecker
```

#### Статические методы проверки

Каждый возвращает `bool` (`True` = фильтр пройден).

| Метод | Класс фильтра | Описание | Ключевые атрибуты |
|-------|--------------|----------|-------------------|
| `check_computer` | `FilterComputer` | Соответствие имени компьютера | `name`, `type` (`'NETBIOS'` или `'DNS'`) |
| `check_domain` | `FilterDomain` | Соответствие домену | `name`, `userContext` |
| `check_date` | `FilterDate` | Соответствие дате | `period` (`'WEEKLY'`/`'MONTHLY'`/`'YEARLY'`), `dow`, `day`, `month`, `year` |
| `check_user` | `FilterUser` | Соответствие пользователю или SID | `name`, `sid` |
| `check_group` | `FilterGroup` | Соответствие членству в группе | `name`, `sid`, `userContext` |
| `check_variable` | `FilterVariable` | Соответствие переменной окружения | `variableName`, `value` |
| `check_time` | `FilterTime` | Диапазон времени суток | `begin`, `end` (формат ISO) |
| `check_cpu` | `FilterCpu` | Минимальная частота ЦП | `speedMHz` |
| `check_battery` | `FilterBattery` | Наличие батареи | (нет) |
| `check_disk` | `FilterDisk` | Минимальное свободное место на диске | `drive` (`'%SystemDrive%'`), `freeSpace` (ГБ) |
| `check_language` | `FilterLanguage` | Локаль системы/пользователя | `language` (LCID), `default`, `system` |
| `check_ram` | `FilterRam` | Минимальный объём ОЗУ | `totalMB` |
| `check_file` | `FilterFile` | Существование файла/папки | `path`, `type` (`'EXISTS'`), `folder` (`'0'`/`'1'`) |
| `check_iprange` | `FilterIpRange` | IP-адрес в диапазоне | `min`, `max`, `useIPv6` |
| `check_macrange` | `FilterMacRange` | MAC-адрес в диапазоне | `min`, `max` |

#### Методы класса

| Метод | Описание |
|-------|----------|
| `reset_cache()` | Очистить все внутренние кэши (вызывать между сеансами обработки GPO). |

#### Имена доменов

`check_domain()` получает сведения о домене из текущего контекста Kerberos
(или контекста целевого пользователя для User-фильтра). Ожидаемое имя с точкой
сравнивается с FQDN, остальные имена — с NetBIOS.
Публичного hook для подмены функции разрешения домена нет.

---

## TimedExecution

`gpoa_lib.util.timing.TimedExecution`

Context manager для измерения времени выполнения через `time.monotonic()`.

| Атрибут  | Тип     | Описание |
|----------|---------|----------|
| `name`   | `str`   | Метка для блока измерения. |
| `elapsed`| `float` | Прошедшее время в секундах (доступно после выхода из блока). |

```python
from gpoa_lib.util.timing import TimedExecution

with TimedExecution('my_operation') as t:
    do_work()
print(f'{t.name}: {t.elapsed:.3f}s')
```

---

## Вспомогательные функции

`gpoa_lib.util.util`

| Функция | Сигнатура | Описание |
|---------|-----------|----------|
| `get_machine_name()` | `() -> str` | Получить NetBIOS-имя машины (напр. `DC0$`). |
| `is_machine_name(name)` | `(str) -> bool` | Проверить, является ли имя именем машины. |
| `get_homedir(username)` | `(str) -> str` | Получить путь к домашнему каталогу пользователя. |
| `get_user_info(username)` | `(str) -> pwd.struct_passwd` | Получить запись passwd (кэшируется). |
| `homedir_exists(username)` | `(str) -> bool` | Проверить существование домашнего каталога. |
| `mk_homedir_path(username, homedir_path)` | `(str, str) -> None` | Создать полный относительный путь внутри существующего домашнего каталога. Новые каталоги получают UID/GID пользователя; владельцы и права существующих не меняются. Абсолютные пути, `..` и символические ссылки внутри домашнего каталога отклоняются. |
| `string_to_literal_eval(string)` | `(str) -> any` | Безопасно вычислить строковый литерал. |
| `get_uid_by_username(username)` | `(str) -> Optional[int]` | Разрешить имя пользователя в UID; вернуть `None` для неизвестной учётной записи. Другие ошибки поиска могут выйти как исключения. |
| `runcmd(command_name)` | `(list) -> Optional[tuple[int, str]]` | Вернуть (код возврата, stdout), включая ненулевой код; при перехваченной ошибке запуска/чтения/ожидания вернуть `None`. Проверяйте результат до распаковки. |
| `traverse_dir(root_dir)` | `(str) -> list[str]` | Рекурсивно получить список файлов. |
| `utc_to_local(utc_str)` | `(str) -> str` | Преобразовать метку времени UTC в локальное время. |

---

## Раскрытие Windows-переменных

`gpoa_lib.util.windows_vars`

| Функция / метод | Описание |
|-----------------|----------|
| `expand_windows_var(text, username=None)` | За один проход раскрывает поддерживаемые макросы `%NAME%`; имена нечувствительны к регистру, неизвестные макросы остаются без изменений. |
| `WindowsVarExpander.expand(text, username=None)` | Метод класса с тем же контрактом раскрытия. |
| `WindowsVarExpander.clear_cache()` | Очищает кэш карт макросов и XDG-каталогов рабочего стола. |

К значениям путевых макросов добавляется завершающий `/`. К значениям
`%USERNAME%`, `%LOGONUSER%`, `%COMPUTERNAME%`, `%DOMAINNAME%`, `%LDAPUSERSID%` и
`%CURRENTPROCESSID%` он не добавляется. `%COMPUTERNAME%` удаляет только конечный
`$` машинной учётной записи; сама `get_machine_name()` по-прежнему возвращает
имя учётной записи.

SID для `%LDAPUSERSID%` определяется только при явном запросе полного макроса
и переданном `username`. Раскрытие `%HOME%` и других обычных макросов не требует
SID пользователя. Это не означает полного отсутствия иных обращений к NSS
или обнаружения домена. Без `username` макросы `%USERNAME%`, `%LOGONUSER%` и
`%LDAPUSERSID%` не раскрываются; путевые макросы используют машинные значения
по умолчанию.

Если имя и UID пользователя совпадают в `/etc/passwd` и разрешённой NSS-записи,
используется существующее синтетическое локальное пространство:
`S-1-5-21-0-0-0-<UID>`. Для совпадающей локальной записи root получается
`S-1-5-21-0-0-0-0`, без доменного поиска SID. Это не выданный AD SID и не
доказательство членства в домене или прав доступа.

Диапазоны UID не используются для определения локальных и доменных учётных
записей. При совпадении имени с другим NSS UID либо недоступности локальной
базы passwd сохраняется обнаруженный доменный контекст, а не принудительно
выбирается локальный SID. При наличии домена SID по-прежнему разрешается
через существующую логику SSSD/winbind с диагностикой отказов;
её fallback `local-<username>` не является AD SID. Если значение SID не удалось
добавить, исходный макрос сохраняется. Карты с SID и без него кэшируются
раздельно для каждого пользователя.

```python
from gpoa_lib.util.windows_vars import WindowsVarExpander, expand_windows_var

# На хосте, где root разрешается в совпадающую локальную запись passwd:
sid = expand_windows_var('%LDAPUSERSID%', 'root')
assert sid == 'S-1-5-21-0-0-0-0'
WindowsVarExpander.clear_cache()
```

---

## Функции путей

`gpoa_lib.util.paths`

| Функция | Возвращает | Описание |
|---------|------------|----------|
| `get_custom_policy_dir()` | `str` | `/etc/local-policy` |
| `local_policy_path(default_template_name='default')` | `Path` | Каталог шаблона локальной политики. |
| `cache_dir()` | `Path` | `/var/cache/gpupdate` |
| `file_cache_dir()` | `Path` | `/var/cache/gpupdate_file_cache` |
| `file_cache_path_home(username)` | `str` | `~user/.cache/gpupdate` |
| `local_policy_cache()` | `Path` | Каталог кэша локальной политики. |
| `get_dconf_config_path(uid=None)` | `str` | Каталог INI dconf (`/etc/dconf/db/policy.d/` или `policy{uid}.d/`). |
| `get_dconf_config_file(uid=None)` | `str` | Путь к INI-файлу dconf. |
| `get_dconf_db_path(db_name)` | `str` | Путь к каталогу INI для произвольной базы данных (`/etc/dconf/db/{db_name}.d/`). |
| `get_dconf_db_file(db_name)` | `str` | Путь к INI-файлу для произвольной базы данных (`/etc/dconf/db/{db_name}.d/{db_name}.ini`). |
| `gpupdate_plugins_path()` | `str` | Путь к встроенным плагинам. Не используется `plugin_manager`: внешние плагины по умолчанию берутся из `/usr/lib/gpoa/plugins/` (либо явного `plugin_dirs`), а встроенные Certificates/DM импортируются отдельно из `gpoa_lib`. |
| `get_desktop_files_directory()` | `str` | `/usr/share/applications` |

### UNCPath

`gpoa_lib.util.paths.UNCPath`

Разбирает пути UNC (`\\сервер\ресурс`) или URI (`smb://сервер/ресурс`).

| Метод | Возвращает | Описание |
|-------|------------|----------|
| `get_uri()` | `str` | Преобразовать в URI `smb://`. |
| `get_unc()` | `str` | Преобразовать в UNC-путь `\\`. |
| `get_domain()` | `str` | Извлечь домен/имя сервера. |
| `get_path()` | `str` | Извлечь компонент пути. |
