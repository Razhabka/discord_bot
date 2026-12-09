# AUDIT — Discord-бот «Мрачный Жнец» (allods-grimreaper)

- Дата аудита: 2026-12-09
- Статус: **ВСЕ проблемы OPEN, код не правился** (решение отложено пользователем)
- Охват: все 55 .py-файлов проекта; внутренности pycord 2.6.1 (ViewStore/dispatch/modal); обе SQLite-БД (read-only запросы); HTTP-проверка картинок; git diff незакоммиченных изменений.
- Формат: у каждой проблемы есть ID (`R-xx` потеря контекста при рестарте, `B-xx` баги, `C-xx` гонки/целостность, `F-xx` хрупкость, `D-xx` мёртвый код, `E-xx` факты окружения). severity: critical / high / medium / low.
- Как пользоваться: грепать по ID; перед фиксом перепроверять строки (могли съехать); после фикса менять `Статус: OPEN` → `FIXED (дата, коммит)`.

## Незакоммиченные изменения на момент аудита (git diff, ветка fix)
- `bot/pve_application/discord_ui.py`: в строки заявки ПВЕ добавлен таймстамп `[YYYY-mm-dd HH:MM:SS]` (усугубляет C-01 — лимит 1024 символа на поле).
- `bot/rcd_aplication/rcd_aplication.py`: опечатка в лог-строке (безвредно).

---

## 0. Факты окружения (проверено)

### E-01 · Две разные БД, живая — bot/discord_bot.db
- Файлы: `discord_bot.db` (корень) и `bot/discord_bot.db`. Оба существуют.
- `database_url='sqlite+aiosqlite:///./discord_bot.db'` (bot/core/config.py) и `sqlite3.connect('discord_bot.db')` (bot/reminder/functions.py:10) — относительные пути → выбор файла зависит от CWD процесса.
- Живая БД — `bot/discord_bot.db`: PveApplication=4 строки, AppMemberListPve=1, important_channel=1 (`role_app_channel_id=1510009412968906893`), reminds=8, DateInfoPve=`<t:1801589400:F>`.
- В корневой БД: RoleApplicationData=1 (`СанБойПророк`, `0Выдать` — остаток тестового запуска из корня), **таблицы reminds НЕТ**.
- В bot/ БД есть легаси-таблицы: GroupChannel, UserCard, GuildFact, MemorableThing, pending_additions, PendingAddition (см. D-09).

### E-02 · Хардкод-картинки Discord CDN протухли (404)
- Проверено HTTP GET 2026-12-09: ACCESS_IMAGE_URL, AUCTION_IMAGE_URL, GUILD_IMAGE_URL → **404**. Подписанные `ex=`-параметры истекли.
- Файл: `bot/core/variables.py` (все *_IMAGE_URL / *_URL с cdn.discordapp.com / media.discordapp.net).
- Следствие: картинки в access_embed/denied_embed/аукционе/гильдии не грузятся. Остальные ссылки того же вида — подозреваемые, перепроверить все.

### E-03 · Поведение pycord 2.6.1 (проверено по исходникам в .venv)
- `ViewStore.add_view` (discord/ui/view.py:593): ключ `(component_type, message_id, custom_id)`; при дубликате — **молчаливая перезапись, побеждает последняя регистрация**.
- При отправке сообщения с view: `state.store_view(view, ret.id)` (discord/abc.py:1684, state.py:388) → runtime-диспетчеризация идёт по message_id (коллизии custom_id не мешают, пока бот жив).
- После рестарта on_ready регистрирует view **без message_id** → коллизии custom_id разрешаются last-win (см. R-07).
- `Item.refresh_state` (discord/ui/item.py:75) — **no-op для кнопок**: состояние кнопок (label/style/disabled) из сообщения при dispatch НЕ восстанавливается (см. R-05).
- `ViewStore.dispatch` не проверяет disabled зарегистрированного item → callback выполняется даже если в памяти кнопка disabled.
- Опциональные InputText: значение берётся из `data["value"]` (input_text.py:212); если придёт None — `str(None)`='None' (см. F-05).

### E-04 · В БД есть активная ПВЕ-сессия
- 4 message_id + дата в bot/discord_bot.db → ближайший рестарт сломает приём заявок (R-03) и опрос (R-04). Не теория.

### E-05 · 8 протухших напоминаний в БД
- bot/discord_bot.db, таблица reminds (схема: id, author_id, message, remind_date, target_id — 5 колонок).
- Даты: 6 строк 2026-05-07, **2 строки 2027-05-07** (жертвы бага «прошедшая дата → +1 год», B-16). Не удаляются и не восстанавливаются (R-02).

---

## 1. Потеря контекста при перезапуске (R)

### R-01 · critical · Аукцион теряется полностью
- Файлы: `bot/auction/auc_buttons.py:21-22` (`final_time`, `channel_last_message_dict` — module-level dict), BidButton (~335), StartAucModal.callback (~70-140), check_timer (~430), auto_stop_auc (~460).
- Суть: всё состояние (время окончания, сообщение, view, button_mentions) только в памяти. BidButton создаётся **без custom_id**, view не регистрируется через add_view → после рестарта кнопки мертвы. Таймер = `sleep_until` + polling-coroutine внутри callback'а модалки → умирает при рестарте, аукцион никогда не завершается сам. В БД ничего не пишется (auc_orm не используется, D-01).
- Направление фикса: персистить аукцион (сообщение, лоты, ставки, stop_time) в БД; custom_id вида `auc_{name}_{index}`; восстановление таймеров и view в on_ready; либо при старте явно завершать/гасить все активные аукционы.
- Статус: OPEN

### R-02 · critical · Напоминания теряются полностью, восстановление сломано
- Файлы: `bot/reminder/reminder.py` (StartRemindModal.callback, `sleep_until(remind_date)` ~105), `bot/reminder/functions.py:17,26,32-43`.
- Суть: отправка живёт в coroutine callback'а модалки → рестарт убивает напоминание. `send_reminders()` нигде не вызывается; распаковывает 3 поля из 5 (`user_id, message, remind_date = remind` → ValueError); `delete_remind_from_db` удаляет по столбцу `user_id`, которого нет (есть author_id/target_id) → OperationalError. После успешной отправки строка из БД не удаляется. Таблица reminds есть только в bot/ БД (E-01) → при запуске из корня INSERT падает `no such table`.
- Направление фикса: отдельная таблица через SQLAlchemy-модель; планировщик, восстанавливающий напоминания из БД при старте; удаление строки после отправки; исправить имена колонок.
- Статус: OPEN

### R-03 · critical · ПВЕ: min_gear_score теряется → все заявки падают после рестарта
- Файлы: `bot/bot_run.py:100` (`bot.add_view(discord.ui.View(PveAppButton(), timeout=None))`), `bot/pve_application/discord_ui.py:281` (PveAppButton.__init__ default None), :129/:741 (модалки), проверка `int(gear_score) < self.min_gear_score` (~205, ~770).
- Суть: при рестарте кнопка восстанавливается с min_gear_score=None → `int < None` → TypeError → «❌ Заявка была не принята» у всех. То же для ЛС `PrivateMessageView()` (bot_run.py:~48, discord_ui.py:665).
- Направление фикса: хранить min_gear_score в БД (DateInfoPve/отдельный ключ) и читать при восстановлении view; либо передавать в callback из БД, а не из instance.
- Статус: OPEN

### R-04 · high · ПВЕ: StartPVEButton не перерегистрируется при старте
- Файлы: `bot/bot_run.py` (on_ready — нет add_view(StartPVEButton)), `bot/pve_application/discord_ui.py:548`.
- Суть: селекты «ВыберитеИгроков»/«Спросить всех с ролью ПВЕ» в админ-канале после рестарта мертвы (custom_id 'ВыберитеИгроков' к тому же коллизирует с РЧД, R-07).
- Направление фикса: регистрировать StartPVEButton в on_ready с уникальными custom_id и восстановленным min_gear_score.
- Статус: OPEN

### R-05 · high · РЧД: состояние тумблера/списков теряется
- Файлы: `bot/rcd_aplication/rcd_aplication.py` (CreateRCDList ~470-560: create_list_callback, tumbler_callback), `bot/bot_run.py:~85-93` (свежий CreateRCDList()), E-03.
- Суть: «какой список активен / создан ли второй / все ли оповещения отправлены» хранится только в стиле кнопок на сообщении. После рестарта регистрируется свежий view с дефолтами; pycord не восстанавливает состояние кнопок из сообщения. Клик по тумблеру сбрасывает его в «1️⃣», «Создать второй список» снова активна → повторный клик добавляет ТРЕТИЙ embed (`during_embeds.append`). Таблица ButtonInfo + ORM-методы (get_toogle_button_info и т.д.) есть, но не используются (D-02).
- Направление фикса: персистить состояние тумблера/кнопок (ButtonInfo или чтение состояния из components сообщения при dispatch) и восстанавливать view в on_ready.
- Статус: OPEN

### R-06 · high · Группы КП: панели без строк в БД не восстанавливаются; каналы не отслеживаются
- Файлы: `bot/set_group/set_group.py` (SetGroup.callback ~830 — создаёт панель без записи в БД; CategorySelect ~700 — создаёт каналы без сохранения ID; delete_callback ~250), `bot/core/orm/set_group_orm.py` (get_all_active_groups — только из GroupMember; update_group_channel_by_type/get_group_channels не вызываются), `bot/bot_run.py:~50-75`.
- Суть: группа восстанавливается только если есть строки GroupMember. Создал группу, но не нажал «Создать и выдать роли» → после рестарта панель мертва. ID каналов не сохраняются → при удалении группы каналы остаются (сообщение обещает «каналы и роли удалены»); повторный клик плодит дубли каналов.
- Направление фикса: писать группу в БД при создании; сохранять ID каналов; удалять каналы при расформировании.
- Статус: OPEN

### R-07 · critical · Коллизии custom_id РЧД/ПВЕ → misrouting после рестарта
- Файлы: `bot/rcd_aplication/rcd_aplication.py` (AddMemberToListButton custom_id `f'{index}КнопкаДобавления'`, StartRCDButton select 'ВыберитеИгроков', PrivateMessageView 'МеняНеБудет'), `bot/pve_application/discord_ui.py` (AddMemberToListButtonPve — те же id, StartPVEButton 'ВыберитеИгроков', PrivateMessageView 'МеняНеБудет'), `bot/bot_run.py` (порядок add_view), E-03.
- Суть: одинаковые custom_id у разных модулей. Runtime спасает per-message регистрация. После рестарта last-win: ПВЕ-кнопки редактирования классов перезаписывают РЧД-маппинг → **кнопки РЧД-списка правят ПВЕ-список**; «Меня не будет» в РЧД-ЛС уходит в ПВЕ-обработчик; ПВЕ-селект опроса уходит в РЧД-обработчик.
- Направление фикса: уникальные префиксы custom_id (`rcd_...`, `pve_...`); миграция старых сообщений (перевыпуск панелей).
- Статус: OPEN

### R-08 · medium · ApplicationButton регистрируется дважды (env-канал vs БД-канал)
- Файлы: `bot/bot_run.py:~38 и ~80-88`.
- Суть: два источника истины (APPLICATION_CHANNEL_ID из env и role_app_channel_id из БД). Если каналы разные — после рестарта заявки из env-канала уходят в БД-канал (last-win по custom_id 'Заявки').
- Направление фикса: один источник истины; не регистрировать дубль.
- Статус: OPEN

### R-09 · high · on_ready хрупкий: fetch_channel без try → все view не регистрируются
- Файлы: `bot/bot_run.py:~37` (`app_channel = await bot.fetch_channel(APPLICATION_CHANNEL_ID)`).
- Суть: канал удалён/недоступен → исключение обрывает on_ready → НИ ОДИН persistent view не зарегистрирован → все кнопки бота мертвы. Также on_ready может отработать повторно при re-READY (дубли add_view — безвредно, но мусор); `bot.add_view(create_rcd_list_view)` вызван дважды.
- Направление фикса: try/except вокруг fetch_channel; регистрация view не должна зависеть от доступности одного канала.
- Статус: OPEN

### R-10 · high · Относительные пути БД/логов → разные файлы при разном CWD
- Файлы: `bot/core/config.py` (database_url), `bot/reminder/functions.py:10`, `bot/bot_run.py:~25` (log sink 'discord_bot.log').
- Суть: см. E-01. Состояние размазано по двум БД; reminds падает при запуске из корня.
- Направление фикса: абсолютный путь от `__file__`/base_dir для БД и логов; слить/мигрировать две БД.
- Статус: OPEN

### R-11 · medium · Смешанные импорты bot.core / core → два engine
- Файлы: `bot/bot_run.py:5-6` (`from bot.core import async_session_factory` + `from core import settings`), остальные модули импортируют `core`.
- Суть: если оба пути разрешаются — два экземпляра модуля core, два async_engine/пула к одной SQLite → риск `database is locked`, рассинхрон сессий. Запуск работает только при особой конфигурации sys.path/PYTHONPATH.
- Направление фикса: единообразные импорты (один пакетный путь), запуск через `python -m bot.bot_run` с настроенным пакетом.
- Статус: OPEN

### R-12 · low · Эфемерные view/select теряются при рестарте (допустимо)
- Файлы: SetGroup/AddPlayerSelect/RemovePlayerSelect/CategorySelect (set_group.py), SelectMemberToRCD/SelectMemberView, RoleSelectView/CreateOrEditSymbolsList (embed_manager.py) — timeout=None, но custom_id авто-UUID или не зарегистрированы в on_ready.
- Суть: короткоживущие эфемерные панели умирают при рестарте. Приемлемо, но знать.
- Статус: OPEN (принять как есть)

---

## 2. Подтверждённые баги (B)

### B-01 · medium · Картинки CDN 404
- См. E-02. Файл: bot/core/variables.py. Проверено GET-запросами 2026-12-09.
- Фикс: перезалить картинки в постоянный хостинг/аттачмент без ex-подписи или обновлять ссылки.
- Статус: OPEN

### B-02 · critical · comment[1:-1] — крах всей пачки оповещений + обрезка текста
- Файлы: `bot/rcd_aplication/embeds.py:134`, `bot/pve_application/embeds.py:78`; вызовы: rcd_aplication.py notification_callback (~680-760), discord_ui.py NotificationButton (~400-480).
- Суть: comment=None (игрок без комментария) → `None[1:-1]` TypeError; ловится только Forbidden → падает ВСЯ рассылка, session не коммитится (удаления notice откатываются, уже отправленные ЛС остаются). Если comment есть — [1:-1] обрезает первый/последний символы реального текста.
- Фикс: `comment or '—'`, убрать срез [1:-1] (или брать скобки явно).
- Статус: OPEN

### B-03 · high · ПВЕ ЛС-модалка: fields[1] не существует для игроков без роли ПВЕ
- Файлы: `bot/pve_application/discord_ui.py:~800-824` (`field_index = 0 if PVE_ROLE else 1`), `bot/pve_application/embeds.py` app_list_embed — **одно поле**.
- Суть: игрок без роли ПВЕ подаёт заявку через ЛС → IndexError → «❌». (В РЧД два поля — там ок.)
- Фикс: одно поле для всех либо добавить второе поле в app_list_embed ПВЕ.
- Статус: OPEN

### B-04 · critical · Заявки на роль: count-based custom_id + UNIQUE → новые заявки падают после одобрений
- Файлы: `bot/role_application/role_application.py` (send_application/handle_bad_site_work: `f'{count}Выдать'`), `bot/core/models/role_app_models.py:6-11` (acc_btn_cstm_id/den_btn_cstm_id UNIQUE, user_id UNIQUE), `bot/core/orm/base_async_orm.py` insert_data (merge+flush).
- Суть: count уменьшается после удаления одобренной заявки → новый id collide с существующей строкой → IntegrityError → пользователь видит «сайт оружейки недоступен». Воспроизводится при ≥2 pending и одобрении не последней.
- Фикс: id из автоинкремента/uuid, а не count; либо снимать UNIQUE; проверка user_id дубля.
- Статус: OPEN

### B-05 · medium · Заявки на роль: user_id UNIQUE — второй ник того же юзера падает
- Файлы: те же. Дубль проверяется только по nickname, не по user_id.
- Суть: тот же пользователь с другим ником при pending-заявке → IntegrityError → misleading сообщение.
- Статус: OPEN

### B-06 · medium · rename: `if not rename_req_orm` вместо `rename_req_obj`
- Файлы: `bot/rename_request/rename_request.py` get_member_params (~25-35).
- Суть: проверяется ORM-синглтон (всегда truthy) → защита от None не работает → AttributeError на `rename_req_obj.user_id`.
- Статус: OPEN

### B-07 · medium · AcceptRoleButton: obj.user_id до проверки None; нет return; nickname unbound в except
- Файлы: `bot/role_application/role_application.py:~40-110`.
- Суть: `member = ...id=obj.user_id` выполняется до `if not obj`; после проверки нет return; в except используется `nickname`, который может быть не присвоен (если упало на embeds[0]) → UnboundLocalError в обработчике.
- Статус: OPEN

### B-08 · medium · DeniedRoleButton: те же проблемы + nick меняется до модалки отказа
- Файлы: `bot/role_application/role_application.py:~113-175`.
- Суть: obj.user_id без None-проверки; `member.edit(nick=nickname)` до send_modal → ник меняется даже если админ отменил модалку. DeniedRoleModal: inner finally выполняется при не-Forbidden ошибке ЛС → сообщение отредактировано/БД удалена, хотя отправка не удалась (частичное состояние).
- Статус: OPEN

### B-09 · high · Аукцион: seconds_until_date возвращает строку → нет return → stop_time unbound
- Файлы: `bot/auction/auc_buttons.py:~93-105`, `bot/auction/functions.py:66-90`.
- Суть: при плохом формате `timedelta(seconds='Неверный формат...')` → TypeError; except отвечает, но НЕ return → дальше `stop_time` не присвоен → UnboundLocalError на channel.send; final_time не установлен.
- Статус: OPEN

### B-10 · medium · convert_sorted_message отрезает последнюю цифру у чисел без K/M
- Файлы: `bot/auction/functions.py:~50-63`.
- Суть: `'500'` → cost_mult=1, но `float(cost[:-1])` = 50 → неверная сортировка результатов (актуально при start_bid < 1000, который не валидируется, B-24).
- Статус: OPEN

### B-11 · high · convert_to_mention: KeyError для display_name с пробелом → аукцион не завершается
- Файлы: `bot/auction/functions.py:~30-45`, auc_buttons.py auto_stop_auc.
- Суть: label `'100K Ivan Petrov'` → split()[-1]='Petrov' → button_mentions['Petrov'] KeyError → auto_stop падает до edit → сообщение остаётся с кнопками (в памяти disabled, на экране живые) → «зомби-аукцион». Также два юзера с одинаковым display_name перезаписывают button_mentions.
- Статус: OPEN

### B-12 · low · convert_bid округляет → convert_bid_back возвращает другое значение
- Файлы: `bot/auction/functions.py:~8-27`.
- Суть: 1500 → '2K' → обратно 2000; 100500 → '100K'. Сравнение ставок и отображение расходятся с реальной суммой (ставки кратны 100k — для них ок, start_bid — нет).
- Статус: OPEN

### B-13 · medium · Коллизия имён аукционов гасится один раз ('😊')
- Файлы: `bot/auction/auc_buttons.py:~89-91`.
- Суть: третий аукцион с тем же именем перезаписывает final_time/channel_last_message_dict первого → таймеры/сообщения путаются.
- Статус: OPEN

### B-14 · medium · channel.last_message race → автозавершение правит чужое сообщение
- Файлы: `bot/auction/auc_buttons.py:~120-130`.
- Суть: между `channel.send` и присваиванием есть `await interaction.respond`; если в канал придёт другое сообщение — last_message чужой (или None из кэша) → auto_stop edit не туда / None.edit AttributeError (ловится, но сообщение аукциона не обновляется, finally чистит словари → зомби-кнопки).
- Фикс: использовать возвращённый send'ом message, а не last_message.
- Статус: OPEN

### B-15 · medium · /reload_extentions: неверные имена расширений
- Файлы: `bot/bot_run.py:136,140`.
- Суть: reload 'embed_manager.embed_manager' и 'auc_buttons.auc_buttons', а загружены 'build_embeds.embed_manager' и 'auction.auc_buttons' → ExtensionNotLoaded, команда падает (нет error-handler).
- Статус: OPEN

### B-16 · medium · Даты: regex пропускает 00/31.02; прошедшая дата → +1 год молча
- Файлы: `bot/auction/functions.py:66` (seconds_until_date), `bot/rcd_aplication/rcd_aplication.py` RcdDate (~55-80), `bot/pve_application/discord_ui.py` PVEDate (~55-90), `bot/reminder/reminder.py` (~60-90).
- Суть: `([0-2][0-9]|3[0-1])` пропускает день 00; 31.02/31.04 → ValueError; прошедшая дата переносится на год вперёд без предупреждения. Доказательство: reminders на 2027-05-07 в БД (E-05).
- Статус: OPEN

### B-17 · medium · clear_rcd_db_data / clear_pve_db_data: зомби-кнопки + respond до commit
- Файлы: `bot/regular_commands/regular_commands.py:~290-340`.
- Суть: БД очищена, сообщения с кнопками живы → клики падают (obj None). `ctx.respond('✅')` до `session.commit()` → при ошибке коммита двойной ответ.
- Статус: OPEN

### B-18 · medium · validate_amount возвращает None → срез [:None] = весь список
- Файлы: `bot/build_embeds/functions.py:~30-46`, `bot/build_embeds/embed_manager.py` ChooseSimbolsAmount.callback (~720-760).
- Суть: при невалидном количестве отвечает ошибкой и возвращает None; вызывающий не проверяет → `sorted_result[:None]` (всё), cape-срез TypeError. Нет return после ошибки валидации.
- Статус: OPEN

### B-19 · medium · tabards_list: embeds[0] IndexError; нет return после NotFound
- Файлы: `bot/build_embeds/embed_manager.py:~590-620`.
- Суть: `if not lookup_message.embeds[0]` → IndexError если embed нет; после NotFound-ответа нет return → lookup_message unbound → UnboundLocalError (ловится внешним except, пользователь не видит причины).
- Статус: OPEN

### B-20 · medium · edit_embed_description / SetNewDescription: unbound переменные
- Файлы: `bot/build_embeds/embed_manager.py:~300-420`.
- Суть: current_description/picture присваиваются только внутри `if message.embeds:` → иначе UnboundLocalError на send_modal. В SetNewDescription.callback `embed` unbound если embeds пуст (inner try логирует, но продолжает); `set_thumbnail(url='')`/`str(None)`='None' → невалидный URL.
- Статус: OPEN

### B-21 · medium · StopAppButton.except: session unbound/закрыт + деструктивная очистка при любой ошибке
- Файлы: `bot/pve_application/discord_ui.py:~510-535`.
- Суть: except использует session, который может быть не присвоен (ошибка до async with) или уже закрыт; clear_pve_data вызывается при ЛЮБОЙ ошибке → потеря состояния. Сообщение удаляется до очистки БД (частичный сбой → рассинхрон).
- Статус: OPEN

### B-22 · high · calculation_payments: KeyError / DivisionByZero / IndexError / m.payment / нет проверки ролей
- Файлы: `bot/build_embeds/embed_manager.py:~1000-1195`, `bot/core/variables.py` (RANGE_TOP, ID_FROM_RANGE, RATIO_FOR_*).
- Суть: RANGE_TOP[diff] KeyError при diff вне −30…9; RATIO_FOR_WIN[top] KeyError при top≥30 или <1; DivisionByZero при ourScore+opponentScore=0 и при max_realgar=0 (ветка поражения защиты без guard, в отличие от победы); IndexError на коротких строках CSV не ловится (ловится только ValueError); m.payment не присвоен при неожиданных attackOrDef/winOrLose → AttributeError; команда без has_any_role.
- Статус: OPEN

### B-23 · low · Рандомайзер: rand_choice вызывается 2–4 раза (каждый раз новый рандом); 0 = невалидно
- Файлы: `bot/randomaizer/randomaizer.py` RandomModal.callback, `bot/randomaizer/functions.py`.
- Суть: проверка и отображение используют разные случайные результаты; `if not rand_choice(...)` трактует 0 как ошибку. Отрицательные числа в диапазоне превращаются в «никнеймы» (replace('-','-' ) split).
- Статус: OPEN

### B-24 · medium · StartAucModal: int-парсинг без try; нет проверки MIN_BID_VALUE; текст «1 до 24» при лимите 25
- Файлы: `bot/auction/auc_buttons.py:~70-90`.
- Суть: нечисловые lot_amount/start_bid → ValueError без обработки (модалка без try вокруг парсинга); start_bid не валидируется на минимум/кратность; сообщение об ошибке говорит 24, код разрешает 25.
- Статус: OPEN

### B-25 · low · PassBid: «резервная view» — тот же объект, нет return → IndexError
- Файлы: `bot/auction/auc_buttons.py:~180-200`.
- Суть: при len(children)==0 edit(view=reserve) где reserve=self.button_manager (тот же пустой объект), нет return → children[self.index] IndexError → '❌'.
- Статус: OPEN

### B-26 · low · check_timer: None > datetime → TypeError если имя аукциона popped
- Файлы: `bot/auction/auc_buttons.py:~430-455`.
- Суть: при коллизии имён (B-13) final_time.get(name) может стать None → сравнение падает → coroutine умирает, логируется как «Аукцион был отменён».
- Статус: OPEN

### B-27 · medium · auto_stop_auc: None.edit + finally чистит словари → зомби-кнопки
- Файлы: `bot/auction/auc_buttons.py:~460-510`.
- Суть: channel_last_message_dict.get(name) может быть None → AttributeError ловится, но finally pop'ает словари → кнопки в памяти disabled, сообщение не отредактировано → клики дают TypeError (final_time пуст) → '❌'.
- Статус: OPEN

### B-28 · low · RCD «Меня не будет»: уже подавший заявку не может отказаться
- Файлы: `bot/rcd_aplication/rcd_aplication.py:~280-300`.
- Суть: replace только `mention: 🟡` → если строка уже `mention: класс (честь)`, замена ничего не делает, но ЛС удаляется и «Принято ✅». Аналогично ПВЕ (discord_ui.py denied_callback).
- Статус: OPEN

### B-29 · low · ПВЕ-опрос: нет проверки дублей (в РЧД есть)
- Файлы: `bot/pve_application/discord_ui.py` StartPVEButton.ask_callback (~560-590).
- Суть: повторный выбор того же игрока добавляет дубль-строку 🟡; нет проверки appmember/askmember (в РЧД ask_callback проверяет).
- Статус: OPEN

### B-30 · low · ПВЕ: GS ровно 100 обходит минимальный порог
- Файлы: `bot/pve_application/discord_ui.py:~205, ~770`.
- Суть: `if int(gs) > 100 and int(gs) < min` — при gs=100 не срабатывает ни одна ветка → заявка принимается с GS=100 независимо от min_gear_score.
- Статус: OPEN

### B-31 · medium · ReplacementLeader: role_leader.mention при None → AttributeError ПОСЛЕ коммита БД
- Файлы: `bot/set_group/set_group.py:~555-575`.
- Суть: old_leader_role_id может быть None/0 → discord.utils.get(id=None)=None → `logger.info(role_leader.mention)` падает; БД уже закоммичена (лидер заменён), роли не обновлены → рассинхрон. Также нового лидера можно выбрать вне группы (нет валидации).
- Статус: OPEN

### B-32 · medium · delete_callback (КП): обещает удаление каналов, но не удаляет; без подтверждения
- Файлы: `bot/set_group/set_group.py:~250-300`.
- Суть: деструктив в один клик; каналы не удаляются (R-06); сообщение «каналы и роли удалены» вводит в заблуждение.
- Статус: OPEN

### B-33 · medium · MessageModal (массовая рассылка): success/failed unbound в except; 15-мин токен
- Файлы: `bot/build_embeds/embed_manager.py:~1400-1480`.
- Суть: except обращается к success/failed, которые могут быть не присвоены → UnboundLocalError; рассылка с sleep(1) на большую роль может превысить 15-мин срок followup-токена → NotFound; role.members из кэша (C-09).
- Статус: OPEN

### B-34 · medium · Оповещения: fetch_member NotFound обрывает всю пачку
- Файлы: `bot/rcd_aplication/rcd_aplication.py` get_members_by_role (~700), `bot/pve_application/discord_ui.py` (~430).
- Суть: вышедший с сервера участник → NotFound → exception → остальные не оповещены; удаления notice откатываются, уже отправленные ЛС остаются (C-08).
- Статус: OPEN

### B-35 · low · application_embed: member.avatar None / gear_score None
- Файлы: `bot/role_application/embeds.py:~55-85`.
- Суть: set_author(icon_url=member.avatar) — avatar может быть None; add_field(value=player_parms['gear_score']) — может быть None (str(None)='None' в поле); member может быть None (кэш).
- Статус: OPEN

### B-36 · low · РЧД notification: sergaunt_role None → permissions_for(None)
- Файлы: `bot/rcd_aplication/rcd_aplication.py:~730-745`.
- Суть: если роль Старшина не найдена — AttributeError; jump_url логика хрупкая.
- Статус: OPEN

### B-37 · low · КП: max_values 7 для YAGUAR/LEADER vs лимит 6 в add_player
- Файлы: `bot/set_group/set_group.py` SetGroupButton (~880) vs add_player_callback (~190).
- Суть: несогласованные лимиты размера группы.
- Статус: OPEN

### B-38 · low · grant_roles: устаревшие role_id если роль удалена вручную
- Файлы: `bot/set_group/set_group.py:~100-170`.
- Суть: guild.get_role(stale_id)=None и utils.get(name)=None → лидер без роли, но в БД stale id → CategorySelect создаст канал без доступа лидера. base_role_name зависит от display_name лидера → смена имени плодит новые роли.
- Статус: OPEN

### B-39 · low · RemovePlayerFromList: только LEADER_ROLE (лидер группы без роли гильдии не может)
- Файлы: `bot/set_group/set_group.py:~620-640`.
- Суть: несогласовано с другими callback'ами, где разрешён self.leader_id / int(LEADER_ID).
- Статус: OPEN

### B-40 · low · PveApplication: префикс (nickname) добавляется до проверки пустого class_value
- Файлы: `bot/pve_application/discord_ui.py:~180-190`.
- Суть: `if not class_value` никогда не срабатывает после префикса → «Любой класс» не подставляется.
- Статус: OPEN

### B-41 · low · clear_all: ошибка purge оставляет deferred без ответа
- Файлы: `bot/regular_commands/regular_commands.py:~100-140`.
- Суть: except только логирует → пользователь видит «приложение не ответило»; bulk-удаление сообщений старше 14 дней падает.
- Статус: OPEN

---

## 3. Гонки, лимиты, целостность (C)

### C-01 · critical · Лимиты embed-полей 1024 / 6000 — списки заявок и классов
- Файлы: rcd_aplication.py (:199-208, :904), discord_ui.py (:~250-260, :815-824), update_embed в обоих модулях, embed_manager.py (отчёты clear_role/check_roles).
- Суть: списки растут в одном поле (`fields[i].value += ...`). ~12–15 заявок → 1024 → message.edit 400 → заявка «❌», ЛС уже разосланы, БД не закоммичена. Незакоммиченный таймстамп в ПВЕ ускоряет наступление лимита. Суммарный лимит embed 6000 тоже достижим (11 полей × 1024).
- Направление фикса: разбивать по полям/embed'ам/сообщениям или хранить списки в БД, рендерить с пагинацией.
- Статус: OPEN

### C-02 · high · Нет блокировок: одновременные ставки/заявки/клики админов
- Файлы: auc_buttons.py PassBid.callback, role_application.py, панели РЧД/ПВЕ/КП.
- Суть: два юзера одновременно делают ставку — оба читают label, оба проходят валидацию, побеждает последняя запись; гонка продления final_time; одновременные клики по одной панели.
- Направление фикса: asyncio.Lock на аукцион/сессию; оптимистичная проверка перед edit.
- Статус: OPEN

### C-03 · medium · NoticeList: PK = строка members_id; удаление только первой строки
- Файлы: `bot/core/models/rcd_app_models.py:33-37` (NoticeList), pve_models.py (NoticeListPve), rcd_application_orm.py delete_from_notice_list (get_filter_obj_first), pve_application_orm.py (delete by role — все строки).
- Суть: один класс, добавленный разными пачками → несколько строк; РЧД-удаление берёт только первую → призрачные оповещения; другой порядок id = новый PK = дубли уведомлений.
- Статус: OPEN

### C-04 · high · Частичные мутации ролей при сбое
- Файлы: role_application.py AcceptRoleButton (edit nick → add_roles → add_roles → remove_roles), embed_manager.py clear_role, regular_commands.py check_roles.
- Суть: сбой на середине (Forbidden/лимит embed/сеть) → роли в промежуточном состоянии, отчёт может не отправиться; БД-строка заявки остаётся.
- Статус: OPEN

### C-05 · high · clear_role: массовое снятие ролей по display_name, без подтверждения/dry-run
- Файлы: `bot/build_embeds/embed_manager.py:~775-905`.
- Суть: все, чей display_name.lower() не совпал с файлом, теряют Старшину/Ветерана → Гость. Несовпадение Discord-имени и игрового ника = массовые понижения. Ошибка лимита embed → частичное исполнение без отчёта.
- Статус: OPEN

### C-06 · medium · /clear_all (purge) может снести persistent-сообщения бота
- Файлы: `bot/regular_commands/regular_commands.py`.
- Суть: удаление сообщений с кнопками заявок/аукциона/панелями → записи в БД остаются, сообщений нет → зомби-состояние.
- Статус: OPEN

### C-07 · high · Повторный /rcd_application / /pve_application перезаписывает активную сессию
- Файлы: rcd_aplication.py RcdDate.callback, discord_ui.py PVEDate.callback.
- Суть: нет проверки активной сессии; ключи в БД перезаписываются (merge по PK); старые сообщения с живыми кнопками начинают работать с новой сессией (cross-contamination).
- Статус: OPEN

### C-08 · medium · ЛС отправляются до коммита/успешного edit → рассинхрон при сбое
- Файлы: опросы РЧД/ПВЕ (ask_callback), оповещения (notification_callback), заявки.
- Суть: сначала user.send, потом edit/commit; при падении edit/commit пользователи уже получили сообщения, а состояние не сохранено.
- Статус: OPEN

### C-09 · medium · Работа с кэшем участников без fetch/chunk-гарантий
- Файлы: discord.utils.get(guild.members) — role_application, build_embeds/functions.py generate_member_list; role.members — ask_all_veteran_callback (РЧД/ПВЕ), MessageModal, check_roles.
- Суть: неполный кэш → пропуски участников в массовых операциях; member=None → AttributeError.
- Статус: OPEN

### C-10 · medium · stop_callback: сообщение удаляется до очистки БД
- Файлы: rcd_aplication.py stop_callback (~830-880), discord_ui.py StopAppButton.
- Суть: interaction.message.delete() первым; если дальше fetch_message упадёт (сообщение удалено вручную) → БД не очищена, список-сообщение уже удалено → зомби-состояние.
- Статус: OPEN

### C-11 · medium · RenameRequestModel: UNIQUE new_nickname и user_id
- Файлы: `bot/core/models/rename_request_models.py:6-9`, rename_request.py RenameModal.
- Суть: два юзера хотят один новый ник → IntegrityError второму; смена display_name при pending → новый PK + тот же user_id → UNIQUE violation; пользователю показывается сырой текст ошибки.
- Статус: OPEN

### C-12 · low · GroupMember.group_id: Mapped[int], но хранится UUID-строка
- Файлы: `bot/core/models/set_group_model.py`.
- Суть: SQLite терпит (динамическая типизация), на другой СУБД упадёт; аннотация врёт.
- Статус: OPEN

### C-13 · low · RcdApplication/PveApplication.message_id UNIQUE; channel.id хранится в той же таблице
- Файлы: rcd_app_models.py, pve_models.py; insert_message_id(RCD_LIST_CHANNEL, channel.id).
- Суть: смешение message_id и channel_id в одной UNIQUE-колонке; коллизия теоретически возможна; last_message_id из кэша может быть None/устареть (гонка с MESSAGE_CREATE).
- Статус: OPEN

---

## 4. Хрупкость / внешние зависимости (F)

### F-01 · critical · character_lookup: синхронный requests без timeout в event loop
- Файлы: `bot/role_application/functions.py:~30-160` (requests.post/get без timeout=).
- Суть: блокирует ВЕСЬ event loop на время HTTP; зависший сайт = зависший бот. Вызывается из async-callback'ов заявок на роль и ПВЕ.
- Направление фикса: aiohttp/httpx async + timeout; либо run_in_executor.
- Статус: OPEN

### F-02 · high · ПВЕ: нет fallback при недоступной оружейке
- Файлы: `bot/pve_application/discord_ui.py` PveApplication (~180) и RaidChampionDominionApplication (~760): `player_info['gear_score']` от None/'Bad site work' → TypeError.
- Суть: при падении сайта ПВЕ-заявки не принимаются вообще (в заявках на роль есть handle_bad_site_work).
- Статус: OPEN

### F-03 · medium · locale.setlocale при импорте discord_ui.py
- Файлы: `bot/pve_application/discord_ui.py:~7-12`.
- Суть: 'ru_RU.UTF-8' → fallback 'ru_RU'; если обе недоступны — locale.Error роняет загрузку расширения и бот; LC_ALL глобально влияет на форматирование.
- Статус: OPEN

### F-04 · low · Случайный импорт pygments
- Файлы: `bot/pve_application/discord_ui.py:~5` (`from pygments.styles.dracula import comment`).
- Суть: не используется; pygments есть в requirements, но лишняя зависимость модуля.
- Статус: OPEN

### F-05 · low · Опциональные InputText: None → str(None)='None'
- Файлы: embed_manager.py AttentionMessage/MessageModal/SetNewDescription (raw_color), reminder/randomaizer (len(value) при None).
- Суть: если значение придёт None — ложное предупреждение «Неверный формат цвета», либо TypeError на len(None). Перепроверить фактическое поведение pycord/Discord для пустых опциональных полей.
- Статус: OPEN

### F-06 · medium · Хардкод ID/названий ролей/ссылок
- Файлы: `bot/core/variables.py` (LEADER_ID, YAGUAR_ID, WIZARD_ID, MENT_ID, PVP_GODZILLA_ID, названия ролей, ссылки на каналы).
- Суть: допустимо по README (один сервер), но смена ID/имени роли молча ломает проверки (utils.get → None → `None in roles` / add_roles(None)).
- Статус: OPEN (принять как есть, документировать)

### F-07 · low · bot_run: двойное создание discord.Bot при debug_server_id
- Файлы: `bot/bot_run.py:~29-32`.
- Суть: первый инстанс выбрасывается; безвредно, но мусор.
- Статус: OPEN

---

## 5. Мёртвый / сломанный код (D)

### D-01 · auc_orm сломан и не используется
- Файлы: `bot/core/orm/auction_orm.py`, `bot/core/models/auc_models.py`.
- Суть: UserBid(user_id, user_bid, lot_id) — позиционные аргументы в declarative (TypeError); self.add_commit не существует; clear_table(UserBid) с неверной сигнатурой; UserBid.lot_id: intpk с FK на строковый name_auc; AuctionDataInfo.start_auc_user_id UNIQUE (один аукцион на юзера?). Нигде не вызывается.
- Статус: OPEN (удалить или починить при персисте аукциона R-01)

### D-02 · ButtonInfo не используется
- Файлы: `bot/core/models/rcd_app_models.py:45-50`, rcd_application_orm.py (get_toogle_button_info/get_notice_button_info/get_second_list_button_info/update_button_info).
- Суть: инфраструктура для персиста состояния кнопок есть, UI её не вызывает (см. R-05).
- Статус: OPEN

### D-03 · Импорт статистики авторитета никогда не вызывается
- Файлы: `bot/build_embeds/embed_manager.py:78` (_extract_latest_authority_data), `bot/core/orm/authority_stat_orm.py` (replace_snapshot_data).
- Суть: таблица AuthorityStatistic пуста → /get_statistic_authority всегда «данные не найдены». Функция парсинга user.cfg exportData написана, но не подключена ни к одной команде.
- Статус: OPEN

### D-04 · Дубль BotSettings + пустой ORM-файл
- Файлы: `bot/core/models/important_channel.py` (второй BotSettings с тем же __tablename__='important_channel'), `bot/core/orm/important_channel_orm.py` (пустой).
- Суть: important_channel.py сейчас не импортируется; любой его импорт уронит SQLAlchemy («Table already defined»). Мина.
- Статус: OPEN (удалить дубль)

### D-05 · give_role_to / check_roles отключены и сломаны
- Файлы: `bot/regular_commands/regular_commands.py` (setup — закомментированы).
- Суть: give_role_to передаёт в add_roles СТРОКУ (имя роли) вместо Role; check_roles — add_roles(None) при неизвестном ранге, лимиты embed, массовые мутации. Если включить — упадут.
- Статус: OPEN

### D-06 · set_group_orm: каналные методы не используются; create_group_channel_info сломан
- Файлы: `bot/core/orm/set_group_orm.py`.
- Суть: update_group_channel_by_type/get_group_channels не вызываются (R-06); create_group_channel_info передаёт BotSettings(group_id=..., channel_id=...) — несуществующие поля → TypeError.
- Статус: OPEN

### D-07 · send_reminders мёртвая и сломанная
- См. R-02. Файл: bot/reminder/functions.py:32-60.
- Статус: OPEN

### D-08 · SelectMemberToRCD: недостижимый хвост
- Файлы: `bot/rcd_aplication/rcd_aplication.py` select_callback (~330-345).
- Суть: после успешного send_modal выполняется второй send_message('❌') → InteractionResponded → pass. Безвредный мусор.
- Статус: OPEN

### D-09 · Легаси-таблицы в bot/discord_bot.db
- GroupChannel, UserCard, GuildFact, MemorableThing, pending_additions, PendingAddition — моделей в коде нет, не используются.
- Статус: OPEN (почистить при миграции БД)

---

## 6. Приоритеты фикса (предложенный порядок)

| Приоритет | Проблемы | Почему |
|---|---|---|
| P1 | R-03, R-04 | ПВЕ-заявки падают после каждого рестарта; активная сессия в БД прямо сейчас (E-04) |
| P2 | R-07 | Тихая порча чужих списков РЧД/ПВЕ после рестарта |
| P3 | R-01, R-02 | Аукцион и напоминания полностью теряются; нужны персист + восстановление |
| P4 | B-02, C-01 | Крах пачек оповещений и заявок при росте списков (таймстамп усугубляет) |
| P5 | B-04, B-05, C-11 | UNIQUE-коллизии блокируют новые заявки/ренеймы |
| P6 | F-01, F-02, R-10, R-11 | Инфраструктура: блокирующий HTTP, две БД, два engine |
| P7 | R-05, R-06, R-09 | Состояние панелей РЧД/КП, хрупкий on_ready |
| P8 | B-01, E-02 | Картинки 404 — заметно пользователям, но косметика |
| P9 | остальные B/C/F/D | По мере необходимости; D-04/D-05 — мины, убрать рано |

## 7. Журнал верификации (как проверялось 2026-12-09)

- Чтение всех .py проекта + исходников pycord в `.venv/Lib/site-packages/discord/` (ui/view.py ViewStore, ui/item.py refresh_state, abc.py:1684 store_view, state.py:388, ui/input_text.py:212, embeds.py add_field str(value)).
- БД (read-only): `.venv\Scripts\python.exe -c "import sqlite3; sqlite3.connect('file:<path>?mode=ro', uri=True)..."` — список таблиц, схема reminds, count-запросы, даты reminders, ключи PveApplication/important_channel.
- Картинки: `requests.get(url, stream=True).status_code` → ACCESS/AUCTION/GUILD = 404.
- git diff: незакоммиченные изменения в discord_ui.py (таймстамп) и rcd_aplication.py (опечатка).
- НЕ проверялось вживую: поведение пустых опциональных InputText (None vs ''), фактические коллизии после рестарта (вывод из исходников pycord), работа бота в Discord (только статический анализ + прошлый успешный запуск).

## 8. Правила для будущей сессии (фиксы)
- Ничего не править без подтверждения пользователя; этот файл — справочник, не задание.
- Перед фиксом проблемы: перечитать указанные файлы/строки (могли измениться), перепроверить вывод.
- После фикса: обновить `Статус: OPEN` → `FIXED (дата, коммит/описание)`; не удалять записи.
- Помнить про E-01 (две БД) и E-03 (поведение pycord) — они объясняют многие «странные» баги.
- Не реинтродьюсить class-icon thumbnail в application_embed (см. память проекта: только эмблема).
