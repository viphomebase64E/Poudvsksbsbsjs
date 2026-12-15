# mid.md — техническая память проекта

## 0. Contrast (2026-12-13): вторая игра на общей базе

Задача — Android Native Port **Contrast (PS3, NPUB31364)**; рабочая ветка
`arena/a4450e6a-poudvsksbsbsjs` (репозиторий `viphomebase64E/Poudvsksbsbsjs`,
база = импорт `INurasI/Mancjosgagah` @`f5e12ab`, коммит `671450d`). Статус:
`CONTRAST_STATUS.md`; архитектура/карта переиспользования:
`CONTRAST_ARCHITECTURE.md`; совместимость: `CONTRAST_COMPATIBILITY.md`;
тесты: `CONTRAST_TESTS.md`; решения D11–D15 в `DECISIONS.md`.

Сделано (фазы 1 + прототип 2 + каркас 4): `tools/pkg_analyzer.py` (+13 тестов,
suite 89/89) — PKG-контейнер пользователя (authority: ps3recomp
`tools/pkg_extract.py` @`e85647a3`, keystream finalized AES-128-CTR PS3_GPKG /
debug SHA-1); `config/contrast.json` + `compat/contrast_profiles.json`;
`android-contrast/` (PkgInstaller: inspect/quickVerify/MD5/resume-установка;
ContrastLauncherActivity: SELECT GAME → PLAY в собственном дизайне; настройки;
диагностика). Реальный NPUB31364 PKG ещё не разобран; рекомпиляция/запуск не
выполнялись; EBOOT SELF — через D8 после определения key revision (не имитировать).

## 1. Состояние (2026-12-09)

Проект работает на ветке `arena/4393ab81-mancjosgagah`, последний implementation commit —
`d329172` (verified `cellPamf` HLE overlay). GitHub CI run `48350480522` прошёл.
Свежий real Recomp run `48350480632` на этом commit загрузил ISO, прошёл Stage 1 и SELF setup,
но завершился FAIL на строгом Stage 2. Artifact metadata создана и в этот раз;
ZIP/log снова не удалось скачать (`EOF` signed host), published evidence — check-run
`148469319629` annotations.

**Stage 2:** EBOOT `TODO=15556`, `failed_modules=1`, `functions=34537/26860`, `missing=0`;
35 PPU dependencies и 35 HLE handlers unresolved (42 → 36 после учёта шести wired context
handlers, 36 → 35 после verified `cellPamf` overlay; `cellPamf:28B4E2C1` больше нет в списке).
SPU inventory:
2 candidates, 2 registered, 0 unsupported, `complete=True`. Строгий Stage 2 gate не пройден и не менялся.
Local pinned-source audit: 1 244 generated NIDs + 6 runtime context NIDs + 1 verified overlay NID;
scanner parsed 45 direct registrations and completed. Артефакт ZIP недоступен, поэтому эти counters
проверены локальным source scan и annotations, а не manifest download.

**PPU aggregate:** `encoded=15556/15556`, `distinct=4018`, `zero=2665`, `max-repeat=2665`;
Capstone 5.0.7 распознал 108 из 15 556 TODO, не распознал 15 448. Это reference decode,
не доказательство валидности/семантики для PS3 PPU.

Check-run `148427113473` подтвердил все 584/584 opcode-family buckets: 32 с подробными
агрегатами и 552 compact family/count entries. `grouped-TODO=15556`, `module-TODO=15556`,
`ungrouped-TODO=0`. Primary-prefix totals: `op00=10531`, `op3F=1810` (254 buckets),
`op11=634`, `op09=444`, `op01=401`, `op16=351`, `op05=349`, `op13=321` (131 buckets),
`op06=278`, `op04=178` (85 buckets), `op1F=102` (88 buckets); remaining prefixes total 157.
Family annotations использовали 6 сообщений длиной не более 3487 символов; check-run содержит
18 annotations. Unresolved dependency annotation перечисляет 36 оставшихся library/NID
pairs в 1 722 символах; шесть audit-approved runtime handlers больше не unresolved.

Commit `c571164` снял top-32 cap в family metrics и убрал sample-address arrays из metrics/error
summary; gate по-прежнему получает counts. Текущий локальный полный suite: 60/60 tests с
Capstone и 60/60 без; fixtures не являются игровой проверкой. PPU semantics не менялись,
strict gate не ослаблялся. Runtime/APK/запуск игры не подтверждены.

## 2. Текущий конвейер

```
MEGA (публичный ISO, ссылка только в локальном env/GitHub Secret `MEGA_LINK`)
  └─ tools/mega_download.py
       ├─ MEGAcmd (если установлен)
       └─ mega.py==1.0.8 (AES-CTR + MEGA MAC; не сохранять сырой шифротекст API)
            └─ временный каталог Actions runner (ISO не кэшируется/не публикуется)
                 └─ tools/iso_analyzer.py
                      ├─ ISO9660/PVD, PARAM.SFO (реальный PSF entry layout)
                      ├─ SHA-256 ISO и EBOOT/PRX/SPU-кандидатов
                      └─ выборочное извлечение в runner temp
                           └─ инструменты SELF из закреплённого MIT checkout
                                └─ ps3recomp (PPU EBOOT + PRX relocations + SPU ELF)
                                     └─ tools/recomp_stats.py (строгий гейт)
                                          └─ Android-интеграция — только после PASS
```

Последний real run `48350480632` фактически скачал ISO, прошёл Stage 1/SELF setup и запустил Stage 2; strict gate завершился FAIL на 15 556 PPU TODO и 35 unresolved dependencies/HLE imports. Дальнейшие этапы за gate не начаты.

## 3. Структура и статус компонентов

| Компонент | Назначение | Статус |
|---|---|---|
| `tools/mega_download.py` | MEGA-клиент, проверка MAC, SHA-256 и манифест | Реальный ISO скачан в Actions run `48338786385`; бинарник удалён после run |
| `tools/iso_analyzer.py` | ISO9660, PARAM.SFO, структура/хеши модулей, выборочное извлечение | Последний Stage 1 прошёл; metadata artifact создан, но ZIP в этом цикле не скачивался |
| `tools/recompile_game.py` | SELF/fSELF, PPU EBOOT, PRX-релокации, SPU pipeline | Последний real Stage 2 FAIL по 15 556 PPU TODO, continuation и HLE dependencies |
| `tools/recomp_stats.py` | Проверка реального `recompile-manifest.json` | Строгий gate сработал и отказал; игрового PASS пока нет |
| `config/game.json` | Метаданные игры, имя файла, целевое устройство | URL/key удалены; Title ID/регион/версия TBD |
| `compat/` | Профиль конкретной версии Ice Age 3 | `pending-analysis` |
| `android/` | Будущая Android-обвязка | Только описание; за гейтом Stage 2 |
| `runtime/`, `recompiled/` | Runtime и сгенерированный игровой код | Не реализованы/не сохранены в Git |

## 4. Закреплённые внешние проекты

- `ps3recomp` (MIT): `sp00nznet/ps3recomp`, commit `e85647a33ce5f9391788f0e3f52ab395a7fe6a89`.
  Используем его `ppu_loader.py`, `ppu_lifter.py`, `lift_prx.py`, `build_spu_workloads.py`,
  HLE generator и Runtime в будущем. PRX-лифтинг не считается успешным при неизвестном
  типе релокации — `lift_prx.py` должен завершиться без ошибки.
- SELF-инструменты: `timboat/demons-souls-recomp`, commit
  `50e2e9afcb0e0219146a7e19fd2d0c149b75bd45` (MIT). Используются только
  `tools/fetch_keys.py` и `tools/decrypt_self.py`; ключи живут только на runner в
  файле с правами `0600`, не включаются в артефакт.
- `Resistance2Port`: графический ориентир; RPCS3-патч GPL-2.0 не используется как основа.
  Полная история аудита — `docs/AUDIT.md`; notices — `THIRD_PARTY_NOTICES.md`.

## 5. Гейт и интерпретация результатов

`recomp_stats.py` принимает только отчёт `recompile_game.py`. Для Stage 2 нужны:

- все обнаруженные PPU-модули и функции; 100% входных стартовых точек найдены в output;
- ноль PPU `TODO` инструкций, unsupported SPR, отсутствующих продолжений и
  внешних call/branch targets без функции;
- полный PPU import/EBOOT export/PRX export inventory, зависимости по library+NID разрешены,
  ни одного неоднозначного/неразрешённого или статически не связанного импорта;
- каждый внешний PPU NID сопоставлен с зарегистрированным upstream HLE handler;
- подтверждённые ET_EXEC/PRX-релокации;
- полный SPU inventory, все обнаруженные SPU-программы имеют статус `registered`;
- EBOOT/PRX export/import tables разбираются и cross-check-ятся закреплённым `elf_parser.py`;
  synthetic fixtures покрывают путь, и real run сформировал dependency edges, но полный JSON
  artifact не прочитан — per-module completeness flags ещё нужно проверить.
- ноль ошибок pipeline. Если SPU-код не найден, отсутствие SPU нельзя считать
  доказанным автоматически — гейт остаётся FAIL до отдельного подтверждения.

PASS этого инструмента, если когда-либо будет получен, подтверждает только
**статическую генерацию/проверки PPU/SPU**. Он не доказывает компиляцию Runtime,
запуск, работу графики/звука/HLE, прохождение уровней или FPS. Данные тестов игры
нельзя подменять синтетическими JSON-fixtures из unit-тестов.

## 6. Ограничения и целевое устройство

- TECNO Spark Go 1: ARM64, Android 14 Go Edition, 3 GB RAM, 64 GB storage.
- ISO остаётся внешним: не включать в Git, APK, Releases, Actions cache/artifacts;
  workflow загружает только отчёты/метаданные и очищает временные игровые файлы.
- Android 14 SAF/Direct ISO Access, persistable URI, 64-bit offsets, ISO ≥7 GB,
  без загрузки полного диска/всех ресурсов в RAM.
- Настройки Performance/Balanced/Quality, Render Scale/Dynamic Resolution должны
  реально влиять на игру; до реализации это не заявлять.
- Не обещать 60 FPS/полную совместимость без измерений и реального прохождения.

## 7. Следующие шаги

1. Для latest run создан metadata-only artifact `ice-age3-analysis-48338786385` (26 120 bytes, ID `16303451322`); `gh run download` вернул `EOF` на signed storage host. Если потребуется установить Title ID/регион/версию/hash, читать только JSON/Markdown metadata.
2. Все 584 PPU family buckets опубликованы и сверены по сумме; дальнейший PPU decoder/lifter анализ должен опираться на PS3 PPU-authoritative evidence. Приоритетные агрегированные prefixes: `op3F`, `op13`, `op04`, `op1F`. Не публиковать raw words/addresses и не менять неподтверждённую семантику.
3. `tools/hle_nid_symbols.json` содержит исходные 42 hash-validated candidates; после runtime inventory и verified `cellPamf` overlay остаются 35 unresolved. Сначала проверить/исправить ABI `cellL10n` с тестами (две definitions есть, но сейчас несовместимы с зарегистрированным contract), затем изучать/реализовывать остальные imports только по подтверждённому поведению.
4. Продолжить расследование PPU TODO/continuation/inventory с безопасными diagnostics; повторить строгий `recomp_stats.py` после только подтверждённых исправлений. Не менять критерии gate.
5. Только после подтверждённого Stage 2 начинать Android Runtime; затем Vulkan, аудио, ввод, сохранения, Launcher и QA на настоящем TECNO Spark Go 1.
