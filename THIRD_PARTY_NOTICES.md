# Уведомления о сторонних проектах

На текущем этапе сторонние репозитории **не скопированы в рабочее дерево проекта**.
Workflow временно checkout'ит закреплённые ревизии инструментов, удаляет временные
файлы вместе с runner; это не включает игровой код в публичные артефакты.

## ps3recomp

- Репозиторий: <https://github.com/sp00nznet/ps3recomp>
- Используемая ревизия workflow: `e85647a33ce5f9391788f0e3f52ab395a7fe6a89`
- Лицензия: MIT
- Copyright: Ned Heller / sp00nznet (согласно LICENSE закреплённой ревизии).
- Применение: PPU/SPU tooling; Android-интеграция не начата.

## demons-souls-recomp (SELF-tools и Android-референс)

- Репозиторий: <https://github.com/timboat/demons-souls-recomp>
- Используемая ревизия workflow: `50e2e9afcb0e0219146a7e19fd2d0c149b75bd45`
- Лицензия: MIT, Copyright (c) timboat (см. LICENSE указанной ревизии).
- Используемые внешние утилиты: `tools/fetch_keys.py`, `tools/decrypt_self.py`.
  SELF-ключи создаются только во временной среде Actions и не сохраняются.
- В `decrypt_self.py` сохранено указание источника/авторства реализации из
  `sp00nznet/twistedmetal` (MIT; Ned Heller / sp00nznet); при дальнейшем копировании
  файлов соответствующее уведомление и текст лицензии должны быть сохранены.
- Android-часть: `android/env.sh` и структура `android/build_*.sh` адаптированы из
  `android/` этого репозитория (MIT, rev `50e2e9af`); `android_main.cpp` — адаптация
  с сохранением подхода и комментариев; gradle wrapper (Apache-2.0, Gradle Ltd.)
  скопирован из этого репозитория.
- `android/app/src/main/java/kz/inurasi/iceage3/TouchControls.java` — адаптация
  `TouchControls.java` того же репозитория (MIT, rev `50e2e9af`): сохранены подход
  и структура (плавающие стики, CELL_PAD_CTRL-маски, мерж в порт 0, скрытие при
  подключённом геймпаде); расширения (persisted layout, режим редактирования,
  прозрачность) — этого репозитория. SDK-оверлеи `cellFiber`/`win32_compat`/
  `cellPad` в `tools/hle_overlays.py` повторяют зафиксированные подходы
  `patches/ps3recomp-local.patch` этого репозитория (Android fiber no-op,
  affinity через tid, touch-мерж в порт 0, audio background-drop) поверх
  pinned `ps3recomp`.
  Вынесенный фикс affinity (`sched_setaffinity(pthread_gettid_np(pt), ...)`)
  и no-fiber ветка — подход и комментарии перенесены из указанного патча.

## SDL3 (Simple DirectMedia Layer)

- Источник: <https://github.com/libsdl-org/SDL>, релиз `release-3.4.22`
  (собирается `android/build_deps.sh` из апстрим-исходников; в репозиторий не копируется).
- Лицензия: zlib — текст LICENSE.txt поставляется вместе с исходниками SDL.
- Java-сторона `org.libsdl.app` копируется из `android-project` SDL при сборке.

## glslang + SPIRV-Tools

- Источник: <https://github.com/KhronosGroup/glslang>, тег `vulkan-sdk-1.4.363.0`
  (собирается `android/build_deps.sh` c ENABLE_OPT=ON — вместе с
  SPIRV-Tools `vulkan-sdk-1.4.363.0` в `External/spirv-tools` и
  SPIRV-Headers того же тега; в репозиторий не копируется).
- Лицензия: BSD 3-Clause / Apache-2.0 (см. LICENSE.glslang.txt исходников;
  SPIRV-Tools — Apache-2.0).

## Gradle wrapper

- `android/gradlew`, `gradle-wrapper.jar/properties`: Gradle 8.9 wrapper
  (Apache-2.0, Copyright Gradle GmbH/с contributors).

## Resistance2Port

- Репозиторий: <https://github.com/miroslavdanutalexandru-alt/Resistance2Port>
- Рассматривался только в аудите (`docs/AUDIT.md`); его RPCS3-renderer-патч GPL-2.0
  в этот проект не переносится и не используется как графическая основа.
