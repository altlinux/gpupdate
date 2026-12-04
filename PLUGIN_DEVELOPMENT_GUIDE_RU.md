# Руководство по разработке плагинов GPOA

## Введение

GPOA (GPO Applier for Linux) поддерживает систему плагинов для расширения функциональности применения групповых политик.
Плагины позволяют добавлять поддержку новых типов политик и системных настроек без изменения основного кода.

## Архитектура плагинов

### Базовые классы

- **`plugin`** - Абстрактный базовый класс с финальными методами `apply()` и `apply_user()`
- **`FrontendPlugin`** - Упрощенный класс для плагинов с поддержкой логирования

### Менеджер плагинов

- **`plugin_manager`** - Загружает и выполняет плагины из:
  - `/usr/lib/gpoa/plugins/` - системные плагины

### Фазы выполнения и предварительные требования Packages

Существующие плагины сохраняют `execution_phase='after_appliers'`. Ранний
плагин объявляет литеральный атрибут модуля
`execution_phase='before_packages'`; проверка фазы не исполняет посторонние
поздние модули. Ранняя фабрика возвращает плагин, применение которого возвращает
полный `ApplierResult`. Ошибка блокирует Packages, но не независимые встроенные
обработчики.

Все включённые ранние плагины текущего контекста завершаются перед Packages.
Активация по-прежнему задаётся через `Plugins` и список имён классов `PluginsList`;
фаза объявляется в доверенном коде, не выбирается политикой. Отсутствующие или
отключённые плагины не являются обязательными зависимостями, в том числе при
`--noplugins`. Ранний результат applied может явно задать
`metadata['packages_ready']=False`, чтобы блокировать Packages.
Плагин только конфигурации может вернуть `configuration_ready`.
Оба поля не отменяют проверку обновлённых подписанных индексов в Packages.

Без `PluginsList` корректные косвенные и реэкспортированные фабрики выполняются
по объявлениям уровня модуля, даже если проверка не определяет имя класса.
Пустой `PluginsList` отключает все внешние ранние плагины. Непустой список имён
классов требует статически определяемой привязки фабрики: неоднозначная фабрика
завершает раннюю фазу ошибкой без импорта модуля, а не запускает потенциально
отключённый плагин и не разрешает Packages молча. При использовании `PluginsList`
задавайте фабрику с прямой привязкой к классу.

Ранний плагин может отвергнуть отдельные строки без блокировки
Packages: `status='partial'`, без `error` и неуспешных элементов, хотя бы один
пропущенный элемент, буквально `metadata['optional_policy_skips']=True` и без
поля `packages_ready`. Это исключение для входных строк, не ошибок операций
или состояния. Безопасную причину для пользователя задавайте ограниченной очищенной
строкой `policy_diagnostic`; исходные значения, настройки и произвольный текст
исключения могут содержать секреты.

Успешный `applied` без ошибок и failed/skipped-элементов может подтвердить
завершённое снятие через `configuration_absent=True`, `configuration_ready=False`
и отсутствие `packages_ready`. Это разрешает очистку без блокировки Packages.
Не используйте признак для pending или ошибочной работы.

Machine-only плагины не применяются и автоматически не проверяются в User-проходе.
Пользовательский Packages использует существующее системное доверие CA и
конфигурацию репозиториев без подтверждения готовности машинных плагинов.
Отдельная `create_status_checker` остаётся доступной для явных read-only
наблюдений через SDK; обычная ранняя фаза её не вызывает. Само соответствие
конфигурации не доказывает готовность индексов и других внешних условий.

### Соглашение об именовании

Для имени RPM-пакета и репозитория используйте формат
`gpoa-plugin-<name>`. Основной файл Python называйте `<name>_applier.py`.
Для составных имен используйте дефисы в имени пакета и символы подчеркивания
в имени файла Python:

```
RPM-пакет/репозиторий: gpoa-plugin-device-control
Основной файл Python:  device_control_applier.py
```

Например, пакет `gpoa-plugin-udev` устанавливает файл `udev_applier.py`.

### Явный запуск через API

`ApplierPluginRunner` — дополнительный административный API. Он не меняет
штатное обнаружение плагинов GPO и переключатели их включения. Каталог SDK
объединяет встроенные апплаеры и установленные Python-плагины без регистрации
в каждом приложении. SDK читает статические ветки и связи фабрик без импорта.
Существующие литеральные `__registry_path` / `_registry_branch` поддерживаются;
новый плагин может объявить ветки непосредственно в классе:

```python
from gpoa_lib import ApplierResult, FrontendPlugin

class ExamplePlugin(FrontendPlugin):
    registry_branches = ('Software/BaseALT/Policies/Example',)

    def run(self):
        return ApplierResult.not_implemented(self.plugin_name)

def create_machine_applier(data, username=None, fs_file_cache=None):
    return ExamplePlugin(data, username, fs_file_cache)
```

```python
from gpoa_lib import ApplierPluginRunner

runner = ApplierPluginRunner(db_name='local')
result = runner.run(keys=['Software/BaseALT/Policies/Example/Setting'])
```

Режим `branch` требует все настроенные входные ключи веток обработчика.
`selection_mode="exact"` допустим только при безопасном точечном применении;
зависимости выбираются явно и не добавляются молча. `PluginRegistration`
остаётся необязательным способом задать изолированный доверенный каталог.
Необязательные `selection_mode`, `required_keys`, `activation_contract`,
`contexts`, `requires_file_cache` — статические атрибуты класса или модуля.
Шаблон не реализует применение и не выдаёт заглушку за успех.
`list_handlers(detailed=True)` показывает ветки, сущности и фабрики;
`discovery_errors()` объясняет исключённые динамические или неверные объявления.

Нужны `create_machine_applier` и/или `create_user_applier`, возвращающие
`FrontendPlugin` (либо исходный базовый `plugin`), или общая `create_plugin`.
Фабрики с тремя аргументами
сохраняют совместимость. Необязательный четвёртый аргумент `registry_path`
позволяет заменить полную ветку: плагин должен учитывать переданный путь.
Отсутствие User-фабрики или возврат `None` не должны обходиться запуском Machine.

Заявляйте все необходимые ветки и контексты. Объект получает только выбранные
ключи, не всю базу; создание файлового кэша включается явно. Возвращайте честный
`ApplierResult`: успехом считается только `applied` без ошибки и failed/skipped
items. Остальные структурированные статусы сохраняются в `Result.data`, а
bool/None не подтверждают применение. Источники данных, preflight и границы
доверия описаны в `API_REFERENCE_RU.md`.

Для плагина с автоматическим gate задайте `activation_contract='context'`.
Фабрика и конструктор должны принимать keyword `execution_context` и передавать
его до вычисления включённости:

```python
from gpoa_lib import FrontendPlugin, StorageAdapter, ApplierResult
from gpoa_lib.frontend.applier_frontend import check_enabled

class AdaptedPlugin(FrontendPlugin):
    registry_branches = ('Software/BaseALT/Policies/Example',)
    activation_contract = 'context'

    def __init__(self, data, username=None, fs_file_cache=None, registry_path=None,
                 *, execution_context=None):
        super().__init__(data, username, fs_file_cache, registry_path,
                         execution_context=execution_context)
        self.enabled = check_enabled(StorageAdapter.from_dict(data), 'ExampleApplier', True,
                                     execution_context=self.execution_context)

    def run(self):
        if not self.enabled:
            return ApplierResult.skipped('example')
        # Замените на реальную проверенную операцию; заглушка не является успехом.
        return ApplierResult.not_implemented('example')

def create_machine_applier(data, username=None, fs_file_cache=None, registry_path=None,
                           *, execution_context=None):
    return AdaptedPlugin(data, username, fs_file_cache, registry_path,
                         execution_context=execution_context)
```

Шаблон пока не реализует операцию и честно возвращает `not_implemented`.
Без переданного контекста базовый класс использует policy, и обычные GPO-фабрики
сохраняют прежние gates. Не меняйте приватные поля включённости после создания,
не подставляйте GPO-флаги и не используйте `force` как активацию.
`activation_contract='independent'` остаётся значением по умолчанию для уже
независимых плагинов. Это заявление доверенной регистрации,
а не доказательство отсутствия внутренних зависимостей у произвольного плагина.
Explicit не даёт привилегий и не заменяет валидацию, зависимости, поддержку
контекста и авторизацию вызывающего приложения.

### Необязательная read-only проверка соответствия

Соответствие отделено от применения: `check()` проверяет доступность применения,
не состояние ОС. Старые run-only плагины остаются допустимыми и по умолчанию
возвращают `not_implemented`. Реализуйте публичный `status()`, возвращающий
`PluginStatusResult`, не `ApplierResult` или bool. Проверку отчёта и обработку
исключений выполняет SDK при вызове через `ApplierPluginRunner.status()`.
Используйте свежие наблюдения, не `enabled`, `force` или историю применения как
доказательство. Учтите каждый выбранный ключ через `aggregate_status`: `partial`
означает полностью проверенную смесь, не неполное покрытие.

Для opt-in определите или явно реэкспортируйте `create_status_checker` в том же
Python-entrypoint с объявлением веток. Одного метода `status()` недостаточно:
конструктор применения не используется для наблюдения автоматически.
Отдельный протокол фабрики:
`create_status_checker(data, *, username=None, registry_path=None, execution_context=None)`.
Верните `plugin`/`FrontendPlugin`, передайте тот же контекст базовому конструктору,
не прикрепляйте файловый кэш. Импорт, фабрика, конструктор и метод должны быть
read-only: без компиляции storage, записи управляемых файлов и запуска bus/service.
Не используйте stateful-фабрику применения только потому, что обработчик не вызывается.
При отсутствии capability SDK не вызывает legacy-фабрику.

Для identity-before-import, свежего исполнения, общих лимитов и проверки покрытия
используйте `ApplierPluginRunner.status()`: метод уже существующего объекта
не предоставляет такой lifecycle. Факты должны быть ограниченными, JSON-only
и безопасными по конфиденциальности. Доверенный код и изоляция процесса —
**не OS-sandbox**. См. [API_REFERENCE_RU.md](API_REFERENCE_RU.md#проверка-соответствия-без-применения)
и [пример потребителя](EXAMPLES.md#read-only-compliance-with-the-reference-checker).
Reference проверяет только метаданные файлов; production-мерам нужны собственные
явные контракты наблюдения и checker, а не подразумеваемая поддержка.

## Создание простого плагина

### Пример: Базовый плагин с логированием

```python
#!/usr/bin/env python3
#
# GPOA - GPO Applier for Linux
#
# Copyright (C) 2025 BaseALT Ltd.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

from gpoa_lib import ApplierResult, FrontendPlugin


def N_(message):
    """Отметить сообщение для извлечения, не переводя его заранее."""
    return message


class ExampleApplier(FrontendPlugin):
    """
    Пример простого плагина с логированием и работой с реестром.
    """

    registry_branches = ('Software/BaseALT/Policies/Example',)

    # Домен для переводов
    domain = 'example_applier'

    def __init__(self, dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
        """
        Инициализация плагина.

        Args:
            dict_dconf_db (dict): Словарь с данными из реестра
            username (str): Имя пользователя
            fs_file_cache: Кэш файловой системы
            registry_path (str): Переопределение пути в реестре для данных
        """
        super().__init__(dict_dconf_db, username, fs_file_cache, registry_path)

        # Инициализация системы логирования
        self._init_plugin_log(
            message_dict={
                'i': {  # Информационные сообщения
                    1: N_("Example Applier initialized"),
                    2: N_("Configuration loaded")
                },
                'w': {  # Предупреждения
                    10: N_("No configuration found in registry")
                },
                'e': {  # Ошибки
                    20: N_("Failed to apply configuration")
                }
            },
            domain="example_applier"
        )

    def run(self, **kwargs):
        """
        Основной метод выполнения плагина.

        Returns:
            ApplierResult: skipped, not_implemented либо failed в этом шаблоне
        """
        try:
            self.log("I1")  # Плагин инициализирован

            # Получение данных из реестра
            self.config = self.get_dict_registry(
                self._registry_path or self.registry_branches[0])

            if not self.config:
                self.log("W10")  # Конфигурация не найдена в реестре
                return ApplierResult.skipped(self.plugin_name, 'No configuration found')

            self.log("I2")  # Конфигурация прочитана, но ещё не применена

            # Реализуйте и проверьте операцию, прежде чем возвращать applied.
            return ApplierResult.not_implemented(self.plugin_name)

        except Exception as e:
            self.log("E20", {"error": str(e)})
            return ApplierResult.failed(self.plugin_name, str(e))


def create_machine_applier(dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
    """
    Фабричная функция для создания экземпляра плагина для машинного контекста.

    Args:
        dict_dconf_db (dict): Словарь с данными из реестра
        username (str): Имя пользователя
        fs_file_cache: Кэш файловой системы
        registry_path (str): Переопределение пути в реестре

    Returns:
        ExampleApplier: Экземпляр плагина
    """
    return ExampleApplier(dict_dconf_db, username, fs_file_cache, registry_path)


def create_user_applier(dict_dconf_db, username=None, fs_file_cache=None, registry_path=None):
    """
    Фабричная функция для создания экземпляра плагина для пользовательского контекста.

    Args:
        dict_dconf_db (dict): Словарь с данными из реестра
        username (str): Имя пользователя
        fs_file_cache: Кэш файловой системы
        registry_path (str): Переопределение пути в реестре

    Returns:
        ExampleApplier: Экземпляр плагина
    """
    return ExampleApplier(dict_dconf_db, username, fs_file_cache, registry_path)
```

Это шаблон логирования и доступа к реестру, а не реализованный writer политик.
При наличии входных данных он намеренно возвращает `not_implemented`.
Замените эту ветку проверенной операцией и честным структурированным результатом.

## Ключевые элементы плагина

### 1. Регистрация логов

Плагины используют систему логирования с кодами сообщений. `N_()` — определённый
выше локальный маркер модуля: он возвращает исходный идентификатор сообщения
без перевода для последующей обработки логгером и позволяет извлечь его
командой `xgettext --keyword=N_`.

```python
self._init_plugin_log(
    message_dict={
        'i': {  # Информационные сообщения
            1: N_("Example Applier initialized"),
            2: N_("Configuration loaded")
        },
        'w': {  # Предупреждения
            10: N_("No configuration found in registry")
        },
        'e': {  # Ошибки
            20: N_("Failed to apply configuration")
        }
    },
    domain="example_applier"
)
```

### 2. Работа с реестром

Доступ к данным из реестра через метод `get_dict_registry()`:

```python
self.config = self.get_dict_registry('Software/BaseALT/Policies/Example')
```

### 3. Вывод логов в методе run

Использование зарегистрированных кодов сообщений:

```python
self.log("I1")  # Простое сообщение
self.log("E20", {"error": str(e)})  # Сообщение с данными
```

### 4. Фабричные функции

Плагины должны предоставлять фабричные функции:

- `create_machine_applier()` - для машинного контекста
- `create_user_applier()` - для пользовательского контекста

## Система переводов

### Поддержка локализации

GPOA поддерживает автоматическую локализацию сообщений плагинов. Система использует стандарт GNU gettext.

### Структура файлов переводов

Выберите один из следующих вариантов установки. Это альтернативные варианты;
размещать каталоги переводов в обоих местах не требуется.

Для плагина, установленного вручную, общий каталог переводов размещается рядом
с файлом плагина:

```
/usr/lib/gpoa/plugins/
├── my_plugin_applier.py
└── locale/
    ├── ru/
    │   └── LC_MESSAGES/
    │       └── my_plugin.mo
    └── en/
        └── LC_MESSAGES/
            └── my_plugin.mo
```

Менеджер плагинов обнаруживает только файлы Python непосредственно в
`/usr/lib/gpoa/plugins/`; плагины во вложенных каталогах не обнаруживаются.
Поэтому путь `/usr/lib/gpoa/plugins/my_plugin/locale/` использовать нельзя,
как и нельзя размещать Python-файл в `/usr/lib/gpoa/plugins/my_plugin/`.

RPM-пакет должен устанавливать Python-файл непосредственно в
`/usr/lib/gpoa/plugins/`, а переводы — в стандартный системный каталог gettext:

```
/usr/share/locale/
├── ru/LC_MESSAGES/my_plugin.mo
└── en/LC_MESSAGES/my_plugin.mo
```

Имя файла `.mo` должно совпадать с доменом перевода. Исходные файлы `.po`
устанавливать не требуется.

### Настройка переводов в плагине

1. **Определение домена переводов**:
```python
class MyPlugin(FrontendPlugin):
    domain = 'my_plugin'  # Домен для файлов перевода
```

2. **Инициализация логгера с поддержкой переводов**:
```python
def N_(message):
    """Отметить сообщение для извлечения; логгер переводит его при выводе."""
    return message


self._init_plugin_log(
    message_dict={
        'i': {
            1: N_("Plugin initialized"),
            2: N_("Configuration loaded")
        },
        'e': {
            10: N_("Configuration error")
        }
    },
    domain="my_plugin"  # Домен для поиска файлов перевода
)
```

3. **Использование в коде**:
```python
# Сообщения автоматически переводятся при логировании
self.log("I1")  # Будет показано на языке системы
```

### Создание файлов перевода

Оставьте определение `N_()` и отмеченные шаблоны в модуле плагина. Обычные
строковые значения словаря по умолчанию не извлекаются, а более поздний вызов
`gettext(template)` в логгере не раскрывает эти идентификаторы для `xgettext`.
Не переводите шаблоны внутри `N_()`: логгер выбирает перевод при выводе сообщения.

1. **Извлечение строк для перевода**:
```bash
# Извлечь отмеченные шаблоны без импорта или запуска плагина
xgettext --language=Python --from-code=UTF-8 --keyword=N_ \
    -d my_plugin -o my_plugin.po my_plugin_applier.py
```

2. **Заполнение `msgstr` в полученном каталоге** (фрагмент для русского языка):
```po
# my_plugin.po
msgid "Plugin initialized"
msgstr "Плагин инициализирован"

msgid "Configuration loaded"
msgstr "Конфигурация прочитана"

msgid "Configuration error"
msgstr "Ошибка конфигурации"
```

3. **Компиляция переводов**:
```bash
# Скомпилировать .po в .mo
msgfmt my_plugin.po -o my_plugin.mo

# Для RPM-пакета используется этот вариант:
mkdir -p /usr/share/locale/ru/LC_MESSAGES/
cp my_plugin.mo /usr/share/locale/ru/LC_MESSAGES/my_plugin.mo

# Для плагина, установленного вручную, используется этот вариант:
mkdir -p /usr/lib/gpoa/plugins/locale/ru/LC_MESSAGES/
cp my_plugin.mo /usr/lib/gpoa/plugins/locale/ru/LC_MESSAGES/my_plugin.mo
```

### Лучшие практики для переводов

1. **Используйте полные предложения** - не разбивайте строки на части
2. **Избегайте конкатенации строк** - это затрудняет перевод
3. **Указывайте контекст** - добавляйте комментарии для переводчиков
4. **Тестируйте переводы** - проверяйте отображение на разных языках
5. **Обновляйте переводы** - при изменении сообщений обновляйте файлы .po

### Пример структуры плагина с переводами

```
/usr/lib/gpoa/plugins/
├── my_plugin_applier.py   # Основной код плагина
└── locale/
    ├── ru/
    │   └── LC_MESSAGES/
    │       └── my_plugin.mo
    └── en/
        └── LC_MESSAGES/
            └── my_plugin.mo
```

## API плагинов

### Основные методы

- **`__init__(dict_dconf_db=None, username=None, fs_file_cache=None, registry_path=None, *, execution_context=None)`** - инициализация базы; подкласс может требовать входные данные
- **`run()`** - основной метод выполнения (абстрактный)
- **`apply()`** - выполнение с текущими привилегиями (финальный)
- **`apply_user(username)`** - выполнение с привилегиями пользователя (финальный)
- **`status()`** - необязательная переопределяемая read-only проверка;
  по умолчанию `not_implemented`. Проверку отчёта выполняет
  `ApplierPluginRunner.status()`, не прямой вызов метода объекта плагина.
- **`get_dict_registry(prefix='')`** - получение данных из реестра
- **`_init_plugin_log(message_dict=None, locale_dir=None, domain=None)`** - инициализация логгера
- **`log(message_code, data=None)`** - логирование с кодами сообщений

Параметр `registry_path` позволяет переопределить путь в реестре при
прямом использовании плагина (не через `plugin_manager`):

```python
from gpoa_lib import StorageAdapter
from my_plugin_applier import MyPlugin

storage = StorageAdapter.from_dict({'Custom/Path': {'key': 'value'}})
plugin = MyPlugin(storage.get_dict(), registry_path='Custom/Path')
plugin.apply()
```

### Система логирования

Коды сообщений:
- **I** - Информационные сообщения
- **W** - Предупреждения
- **E** - Ошибки
- **D** - Отладочные сообщения
- **F** - Фатальные ошибки

### Доступ к данным

- **`dict_dconf_db`** - словарь данных из реестра
- **`username`** - имя пользователя (для пользовательского контекста)
- **`file_cache`** - кэш файловой системы для работы с файлами (аргумент конструктора: `fs_file_cache`)

## Контексты выполнения

### Машинный контекст

- Штатный GPO-запуск использует root; standalone-запуск сохраняет права вызывающего
- Применяет системные настройки
- Использует фабричную функцию `create_machine_applier()`

### Пользовательский контекст

- Выполняется с правами указанного пользователя
- Применяет пользовательские настройки
- Использует фабричную функцию `create_user_applier()`

## Возврат статуса выполнения

Возвращайте `ApplierResult` из `run()` для детального отслеживания статуса по
каждому элементу и для standalone-запуска. Следующий фрагмент показывает сборку
результата; замените комментарий применения реальной проверенной операцией:

```python
from gpoa_lib import ApplierResult, FrontendPlugin, ItemStatus

class MyPlugin(FrontendPlugin):
    def run(self, **kwargs):
        items = []
        try:
            # Здесь выполните и проверьте операцию, реализуемую плагином.
            items.append(ItemStatus(key='ssh', action='set', result='success'))
        except Exception as exc:
            items.append(ItemStatus(key='ssh', action='set', result='failed', detail=str(exc)))
        status = 'failed' if any(item.result == 'failed' for item in items) else 'applied'
        return ApplierResult('my_plugin', status, items)
```

Прямые вызовы `apply()`/`apply_user()` сохраняют legacy-ответы `bool`/`None`
для совместимости, но это не структурированные отчёты о применении.
`plugin_manager.results` собирает `ApplierResult`, включая выявленные отказы
user-worker. `ApplierPluginRunner.run()` требует `ApplierResult` и принимает
как успех только полный `applied` без ошибок и с успешными items.
Для операций с несколькими элементами отличайте `partial` от полного отказа и
сохраняйте причины каждого failed/skipped item; не называйте неполное применение успешным.

## Лучшие практики

1. **Безопасность**: Всегда валидируйте входные данные
2. **Идемпотентность**: Повторное выполнение должно давать тот же результат
3. **Логирование**: Используйте коды сообщений для всех операций
4. **Обработка ошибок**: Плагин не должен "падать" при ошибках
5. **Транзакционность**: Изменения должны быть атомарными
6. **Переводы**: Поддерживайте локализацию сообщений
