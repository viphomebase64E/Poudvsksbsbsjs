# Отчёт исследования ISO (Этап 1)

> **Статус: PENDING.** ISO Ice Age 3 ещё не был загружен/проанализирован в GitHub
> Actions. Показанные ниже исходные имя и размер взяты со страницы MEGA; это не
> SHA-256 и не доказательство Title ID/региона/версии. Не считать этот шаблон отчётом.

## Источник
- Имя со страницы MEGA: `Lednikovyj period 3 - E'ra dinozavrov (Russia).iso`
- Заявленный размер со страницы MEGA: 4.11 GB
- Размер по API: TBD
- SHA-256 ISO: TBD
- Время фактической загрузки: TBD

## Идентификация (PARAM.SFO)
| Поле | Значение |
|---|---|
| Title ID | TBD |
| Регион | TBD (только эвристика по Title ID после анализа) |
| APP_VER / версия диска | TBD |
| Название из PARAM.SFO | TBD |
| Статус анализа | TBD |

## Модули
| Тип | ISO-путь | Размер | Формат | SHA-256 |
|---|---|---:|---|---|
| EBOOT | TBD | TBD | SELF/ELF TBD | TBD |
| PRX/SPRX | TBD | TBD | PPU TBD | TBD |
| Standalone SPU ELF | TBD | TBD | SPU TBD | TBD |
| Встроенные SPU ELF | анализируются на Этапе 2 | TBD | TBD | TBD |

## Выводы и ограничения
- Не предполагать, что одного EBOOT достаточно; анализировать все найденные PRX/SPU.
- Для retail SELF нужен подтверждённый decrypt-процесс; `unfself.py` применим к debug/fSELF.
- ISO/извлечённые файлы не коммитить и не помещать в APK/публичные Actions artifacts.
