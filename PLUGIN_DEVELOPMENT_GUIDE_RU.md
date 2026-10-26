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
штатное обнаружение плагинов GPO и переключатели их включения. Доверенное
приложение регистрирует entrypoint, доступные ветки и контексты. Без переданного
каталога регистраций нет; приведённые ниже имена служат только примером:

```python
from gpoa_lib import ApplierPluginRunner, PluginRegistration

registration = PluginRegistration(
    'example', 'example_applier', ('Software/BaseALT/Policies/Example',),
    contexts=('machine',), file_cache=False,
)
runner = ApplierPluginRunner(db_name='local', registrations=[registration])
result = runner.run('example', keys=['Software/BaseALT/Policies/Example/Setting'])
```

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
возвращают `not_implemented`. Реализуйте `_status()` с `PluginStatusResult`, не
`ApplierResult` или bool; не переопределяйте final-style wrapper `status()`.
Используйте свежие наблюдения, не `enabled`, `force` или историю применения как
доказательство. Учтите каждый выбранный ключ через `aggregate_status`: `partial`
означает полностью проверенную смесь, не неполное покрытие.

Opt-in задаётся явно: `PluginRegistration(..., status_factory='create_status_checker')`.
Отдельный протокол фабрики:
`create_status_checker(data, *, username=None, registry_path=None, execution_context=None)`.
Верните `plugin`/`FrontendPlugin`, передайте тот же контекст базовому конструктору,
не прикрепляйте файловый кэш. Импорт, фабрика, конструктор и hook должны быть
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

from gpoa_lib.plugin.plugin_base import FrontendPlugin


class ExampleApplier(FrontendPlugin):
    """
    Пример простого плагина с логированием и работой с реестром.
    """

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
                    1: "Example Applier initialized",
                    2: "Configuration applied successfully"
                },
                'w': {  # Предупреждения
                    10: "No configuration found in registry"
                },
                'e': {  # Ошибки
                    20: "Failed to apply configuration"
                }
            },
            domain="example_applier"
        )

    def run(self, **kwargs):
        """
        Основной метод выполнения плагина.

        Returns:
            bool: True если успешно, False при ошибке
        """
        try:
            self.log("I1")  # Плагин инициализирован

            # Получение данных из реестра
            self.config = self.get_dict_registry(
                self._registry_path or 'Software/BaseALT/Policies/Example')

            if not self.config:
                self.log("W10")  # Конфигурация не найдена в реестре
                return True

            # Логирование данных из реестра
            self.log("I2")  # Конфигурация успешно применена

            return True

        except Exception as e:
            self.log("E20", {"error": str(e)})
            return False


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

## Ключевые элементы плагина

### 1. Регистрация логов

Плагины используют систему логирования с кодами сообщений:

```python
self._init_plugin_log(
    message_dict={
        'i': {  # Информационные сообщения
            1: "Example Applier initialized",
            2: "Configuration applied successfully"
        },
        'w': {  # Предупреждения
            10: "No configuration found in registry"
        },
        'e': {  # Ошибки
            20: "Failed to apply configuration"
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
self._init_plugin_log(
    message_dict={
        'i': {
            1: "Plugin initialized",
            2: "Configuration applied successfully"
        },
        'e': {
            10: "Configuration error"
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

1. **Извлечение строк для перевода**:
```bash
# Извлечь строки из кода плагина
xgettext -d my_plugin -o my_plugin.po my_plugin_applier.py
```

2. **Создание файла перевода**:
```po
# my_plugin.po
msgid "Plugin initialized"
msgstr "Плагин инициализирован"

msgid "Configuration applied successfully"
msgstr "Конфигурация успешно применена"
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

- **`__init__(dict_dconf_db, username=None, fs_file_cache=None, registry_path=None)`** - инициализация
- **`run()`** - основной метод выполнения (абстрактный)
- **`apply()`** - выполнение с текущими привилегиями (финальный)
- **`apply_user(username)`** - выполнение с привилегиями пользователя (финальный)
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
- **`fs_file_cache`** - кэш файловой системы для работы с файлами

## Контексты выполнения

### Машинный контекст

- Выполняется с правами root
- Применяет системные настройки
- Использует фабричную функцию `create_machine_applier()`

### Пользовательский контекст

- Выполняется с правами указанного пользователя
- Применяет пользовательские настройки
- Использует фабричную функцию `create_user_applier()`

## Возврат статуса выполнения

Плагины могут опционально возвращать `ApplierResult` из `run()` для
детального отслеживания статуса по каждому элементу:

```python
from gpoa_lib import ApplierResult, ItemStatus

class MyPlugin(FrontendPlugin):
    def run(self, **kwargs):
        items = []
        try:
            # логика применения...
            items.append(ItemStatus(key='ssh', action='set', result='success'))
        except Exception as exc:
            items.append(ItemStatus(key='ssh', action='set', result='failed', detail=str(exc)))
        return ApplierResult.applied('my_plugin', items)
```

Возврат `bool` или `None` полностью поддерживается для обратной
совместимости. `plugin_manager` собирает `ApplierResult` в
``self.results``.

## Лучшие практики

1. **Безопасность**: Всегда валидируйте входные данные
2. **Идемпотентность**: Повторное выполнение должно давать тот же результат
3. **Логирование**: Используйте коды сообщений для всех операций
4. **Обработка ошибок**: Плагин не должен "падать" при ошибках
5. **Транзакционность**: Изменения должны быть атомарными
6. **Переводы**: Поддерживайте локализацию сообщений
