# CONTRAST_TESTS.md — тесты Contrast-компонентов

> Только фактические результаты. Синтетические фикстуры помечены как синтетика;
> они не заменяют проверку реальным PKG/устройством. Общий suite — `TEST_RESULTS.md`.

## 2026-12-13 — сессия 1 (каркас: PKG-инструмент + лаунчер)

| Проверка | Результат |
|---|---|
| `pytest tools/test_tools.py` | ✅ 89/89 (76 Ice Age 3 + 13 Contrast) |
| AES-128 keystream (FIPS-197 KAT, чистый-python путь) | ✅ совпадает с эталоном и с pycryptodome |
| `pkg_analyzer` finalized-фикстура (roundtrip) | ✅ заголовок/Content ID/таблица/PARAM.SFO/seekable чтение — **синтетика** |
| `pkg_analyzer` debug-фикстура (rev 0, SHA-1 keystream) | ✅ имена разобраны — **синтетика** |
| Отказы: не-PKG, PSP (pkg_type=2), обрезанный файл, чужой ключ | ✅ ValueError с понятными сообщениями |
| Блокеры ожиданий (Title ID/Content ID/размер/MD5) | ✅ verification-флаги + analysis_complete=False |
| Извлечение модулей + path traversal (`../evil`) | ✅ файлы на месте, враждебное имя пропущено и посчитано |
| SPU-кандидат (ELF32 BE, e_machine 0x17) | ✅ найден, извлечён |
| CLI end-to-end (exit 0/1/2) + отчёты md/json | ✅ |
| Гигиена `config/contrast.json` (константы задания, без URL/ключей) | ✅ NPUB31364 / UP4133-… / 899578848 / D9CF42D8… |
| Java-синтаксис `android-contrast/` (tree-sitter, 4 файла) | ✅ 0 ошибок (компиляция против android.jar — в CI сборки, ещё не запускалась) |
| YAML `contrast-ci.yml` | ✅ валиден |

## Что осталось непроверенным (блокеры)

| Проверка | Статус |
|---|---|
| Разбор/установка реального NPUB31364 PKG | ❌ нужен файл пользователя |
| Keystream реального retail PKG (finalized?) | ❌ первый SELECT GAME покажет |
| MD5 реального PKG против D9CF42D8… | ❌ on-device при установке |
| EBOOT.BIN → EBOOT.elf (key revision NPDRM) | ❌ Этап 1/2 (D8) |
| Рекомпиляция PPU/SPU Contrast, гейт recomp_stats | ❌ Этап 2 |
| Запуск игры, Vulkan (Shadow World), звук, тач, геймпад | ❌ Этапы 3–5 |
| Скорость подготовки «1–2 минуты» | ❌ замер на устройстве |

## Шаблон будущих записей

| Дата | Этап | Что проверялось | Результат | Устройство/среда | Ссылка |
|---|---|---|---|---|---|
| | | | | | |
