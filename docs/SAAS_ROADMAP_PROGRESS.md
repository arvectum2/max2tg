# MAX2TG — оперативный прогресс

Отдельный журнал прогресса; исходные критерии и состояния в ROADMAP.md и Spec Kit неизменны.

## Оперативное обновление · 28.11.2026

P0.5b / P2.2b: синтетический Linux-контур, личная версия не изменяется.

- [x] Проверены атомарная ротация nftables, реальные классы клиентов, журналы доставки и авария контроллера.
- [x] Реализованы последовательные поколения, сохранение истории ролей при восстановлении в новом namespace и контроллер обмена подтверждениями. Интеграционный сценарий SIGKILL / новое поколение / сохранённые журналы пройден.
- [x] Накопленный стек #60–#72 включён в main через #72 (merge 1f40431), все исходные commits подтверждены.
- [x] Локальная комплексная приёмка нового блока: 1114/1114 pytest, семь из семи интеграционных режимов Linux, Node syntax и Ruff.
- [x] PR #73 и #74 прошли по шесть удалённых проверок, объединены с main (faba0df).
- [x] Проверяемая остановка точного набора дочерних процессов, подтверждение изоляции прежнего namespace, защищённый режим брокера с отключением при потере lifeline. Четыре интеграционных сценария Linux пройдены; полный локальный pytest 1128/1128.
- [x] Ограниченное по времени разрешение контроллера: запрет запуска до первого heartbeat, закрытие TLS и сокетов при прекращении подтверждённого прогресса. Проверено на Linux с живым координатором и открытым дескриптором.
- [x] Независимый watchdog точного брокера: реальное зависание event loop, остановка через pidfd, закрытие TLS, постоянный журнал STOPPED и отказ повторной активации после открытия новым процессом. Полная локальная приёмка 1162/1162 pytest, Spec Kit 8/8, два итоговых сетевых режима PASS.
- [x] Read-only проверка идентичности cgroup v2 и признака рекурсивной пустоты; на реальном занятом cgroup отказ в подтверждении остановки.
- [ ] Полный делегированный cgroup-контур: управление потомками, доказательство пустого дерева, независимая эксплуатационная оркестрация и восстановление после перезапуска оператора. Делегированный cgroup подтверждён в отдельной ВМ и CI; эксплуатационная интеграция ещё открыта. Автоматический запуск после неопределённой операции запрещён.
- [x] PR #75 и #76 прошли по 6 удалённых проверок, объединены с main (98d0056).
- [ ] P0.5b/P2.2c: отдельные реальные тестовые аккаунты, проверка физического хранилища, длительный простой и изоляция на целевой инфраструктуре. Не закрыто синтетическими испытаниями.

Доказательства: docs/SAAS_GENERATION_RECOVERY_INTEGRATION_20261128.md, docs/SAAS_GENERATION_LEDGER_20261128.md и связанные отчёты ротации/восстановления. PR #72 прошёл все шесть CI-проверок; итоговый новый набор подлежит отдельной приёмке.

Дополнение: docs/SAAS_OPERATOR_BOUNDARY_20261128.md. Исходный ROADMAP.md восстановлен без изменений относительно main; структурный контроль и 8 тестов Spec Kit PASS.

Доказательства нового блока: docs/SAAS_CONTROLLER_LEASE_20261128.md.

Доказательства: docs/SAAS_INDEPENDENT_WATCHDOG_20261128.md.

- [x] Подготовлен и валидирован шаблон отдельной ARM64 Linux-ВМ Lima (Ubuntu 24.04, 2 vCPU, 4 GiB RAM, 24 GiB диск, без общих папок и SSH agent forwarding).
- [x] Создана и запущена max2tg-acceptance (Lima VZ); фактический preflight Ubuntu 24.04.5 ARM64, kernel 6.8.0-147, 2 vCPU, 3905 MiB RAM, ext4 21 GiB свободно, systemd, cgroup v2 rw. Общие папки и SSH agent forwarding отсутствуют; управление SSH только localhost.
- [x] Локальная приёмка делегированного cgroup в max2tg-acceptance пройдена на exact main 9f63eb8: два собственных процесса в дочерних группах остановлены рекурсивно, поддерево пусто, координатор выжил, временный unit и cgroup удалены.
- [x] Реализованы журналируемая остановка выделенной cgroup и привязка подтверждённой остановки к RecoveryTransition; локальные контракты и Linux-регрессия с OwnedCohort пройдены. Полный pytest 1179/1179.
- [x] Двухэтапный синтетический тест SQLite-журналов после аварийного завершения процесса: 3 эффекта, 0 дублей, UNKNOWN сохраняется; проверка обязательного изменения boot ID.
- [x] Обновлённый делегированный тест и двухэтапная приёмка на ext4 после согласованного перезапуска max2tg-acceptance пройдены: exact c6de3d9, boot ID изменился, ACKED/SENT сохранены, UNKNOWN не повторён, 3 эффекта, 0 дублей, SQLite integrity_check OK. Все три временные службы и их cgroup удалены.
- [x] PR #78 (6/6) и #79 (7/7) прошли CI и объединены с main (94a0128).
- [ ] Совместная эксплуатационная приёмка: полный процессный контур с делегированным cgroup, независимым watchdog и новым namespace; затем длительный soak и отдельные реальные аккаунты.
- [x] Одноразовая приёмка реального делегированного cgroup на GitHub-hosted Linux runner пройдена: два собственных дочерних процесса остановлены, поддерево пусто, координатор выжил. PR #77 прошёл 7/7 проверок и объединён с main (9f63eb8).

Протокол: acceptance/README.md.

Новый блок: docs/SAAS_CGROUP_RETIREMENT_PERSISTENCE_20261128.md; скрипт acceptance/run-guest-retirement-persistence.sh.

- [x] PR #80 прошёл 6/6 проверок, объединён с main (fbcf4fc).
- [x] Реализован CohortGuard: два независимых канала прогресса, общая журналируемая остановка группы, запрет admission без обоих начальных сигналов; шесть новых контрактных тестов, полный локальный pytest 1185/1185.
- [x] Приёмка CohortGuard на реальном делегированном cgroup: три сценария пройдены в GitHub Linux и локальной Ubuntu, все временные группы удалены.
- [x] Трёхцикловая проверка смешанной нагрузки на exact 697cca8: 312/312 синтетических сообщений, 0 дублей, 252.377 с, 272.95 MiB peak sampled RAM, стабильные FD/сокеты/потоки.
- [x] PR #81 прошёл 8/8 проверок и объединён с main (71b8548).
- [x] PR #82 прошёл 6/6 и объединён с main (445a5a2).
- [x] PR #83: зафиксирована гонка TTL в Docker CI, исправлена в #85 и проверена 8/8; стек включён в main только после исправления.
- [ ] Совместная приёмка настоящих клиентских компонентов с CohortGuard и многочасовой soak; реальные аккаунты остаются отдельным этапом.

Доказательства: docs/SAAS_COHORT_GUARD_20261128.md.

- [x] Привязаны сигналы прогресса к фактическому циклу PinnedBroker и проверке текущего поколения/ядра в GenerationController; три отдельные сетевые регрессии Linux пройдены; полный локальный pytest 1192/1192.
- [x] Приёмка настоящего PinnedBroker в составе CohortGuard (контроллер-имитатор, без upstream): exact f13997b, три локальных гостевых испытания PASS; hosted delegated-cgroup PASS. Временные службы и группы удалены.
- [x] Подготовлен отдельный ручной часовой soak: 40 циклов, 4160 сообщений, прежние ограничения и все окна простоя; контракт расписания проверен.
- [ ] Фактический часовой прогон свежей сборки, совместная интеграция реального контроллера/брокера/клиентов и проверка восстановления.

Доказательства: docs/SAAS_VERIFIED_PROGRESS_20261128.md.

- [x] Исправлена граничная гонка TTL ротации; пять реальных повторов SIGKILL по трём аварийным точкам прошли, четыре сетевые регрессии PASS.
- [x] Добавлен закрытый по умолчанию gate PinnedBroker в новом режиме; повторная проверка двух lease перед допуском. Контрактные тесты PASS; финальный полный pytest 1204/1204.
- [x] Повторная приёмка нового gate на делегированной cgroup: три сценария в гостевой Ubuntu и GitHub Linux пройдены, pre-admission CONNECT отклонены, брокер остановлен, временные группы удалены. PR #85 8/8 CI, объединён с main (e690cb3); #83–84 включены по ancestry, #84 закрыт как superseded.
- [ ] Настоящий контроллер в общей изолированной группе: rootless user/net namespace в Ubuntu отклонён (uid_map EPERM), настройки безопасности не ослаблены. Нужна отдельная проверенная граница привилегий.
- [x] Часовой soak: оператор разрешил запуск; GitHub Actions run 46166673772, exact main e690cb3, workflow_dispatch, job 141045635783; запуск подтверждён.
- [x] Часовой synthetic soak принят: run 46166673772, exact e690cb3, 4160/4160 эффектов, 0 дублей, 40 циклов, 3584.684 с, 1098 замеров, 207 idle; peak sampled RAM 282.74 MiB, рост FD/сокетов/потоков между idle-точками 0, cleanup PASS.
- [ ] Многочасовая приёмка и совместный lifecycle с реальным контроллером/клиентами остаются открытыми.
- [x] PR #86 повторный CI 6/6, объединён с main fd09a14; первоначальный TimeoutExpired в teardown сохранён как отдельная регрессия.
- [x] Исправление teardown тестового echo-сервера: явное закрытие собственных transport, ограниченные handshake/остановка, принудительный reap только собственного дочернего процесса с сохранением ошибки. 3/3 целевых теста, 3/3 реальных Linux повторов, 1207/1207 pytest, Spec Kit 8/8.
- [x] PR #87: удалённый CI 6/6, объединён с main dd552b7.

Доказательства: docs/SAAS_BOUNDED_ADMISSION_TTL_20261128.md.

- [x] Создан ограниченный read-only KernelObserver: один удерживаемый namespace, приватный seqpacket, точный запрос и свежий снимок; 11/11 контрактов Linux.
- [x] Реальный GenerationController без capabilities проверяет ядро через observer: два подтверждённых heartbeat, после чужой таблицы третий запрещён; реальный network-none Linux PASS (3/3 повторов); локальная регрессия 1207 PASS, 11 Linux-only отдельно PASS на Linux.
- [x] PR #88: удалённый CI 6/6, объединён с main 89e6752.
- [x] Подготовлена совместная приёмка настоящих наблюдателя, контроллера, брокера и CohortGuard: точная служба, private network, передача одного FD с проверкой peer credentials, два аварийных режима. Linux протокол 17/17, held-controller EOF/foreign 2/2, macOS pytest 1207 PASS (17 Linux-only отдельно PASS).
- [x] Совместный реальный systemd/cgroup прогон 2/2 в hosted Linux, exact c5d77e0, job 141076674350: actual observer/controller/broker, по 4 свежих снимка, durable RETIRED, пустая группа, service removed. PR #89 9/9, main 272ef4f.
- [x] Одноразовый stopped-only канал заранее утверждённой ротации, 4/4 реальных Linux сценария: успех, неверный grant, потеря stop evidence, потеря receipt.
- [ ] Удалённая приёмка нового канала, интеграция с настоящим live controller и безопасной quiescence: права на live mutation не предоставлены.

Доказательства: docs/SAAS_BOUND_KERNEL_OBSERVER_20261128.md.

Доказательства: docs/SAAS_JOINT_OBSERVED_COHORT_20261128.md.

- [x] Подготовлены четырёхчасовой (160 циклов, 16640 эффектов) и суточный (960 циклов, 99840 эффектов) непрерывные synthetic режимы, не меняя ранее принятую часовую схему; контракты 17/17.
- [ ] Четырёхчасовой фактический прогон после CI точной ревизии; суточный требует выделенного Linux runner (GitHub-hosted 6h limit, self-hosted count 0).
- [x] Уточнён отдельный протокол полевой приёмки с двумя MAX аккаунтами и изолированными Telegram назначениями (docs/SAAS_REAL_ACCOUNT_ACCEPTANCE_20261128.md; исходный P1_FIELD_ACCEPTANCE не изменён).
- [ ] Реальные тестовые аккаунты/согласие и выделенная среда не предоставлены; никакого обращения к личному мосту.

Доказательства: docs/SAAS_EXTENDED_SOAK_20261128.md.

- [x] PR #90: 6/6 CI, четыре stopped-only kernel сценария подтверждены hosted, main 0ae5752.
- [x] Длительные пресеты опубликованы: PR #91, исходный ea2e802; перед запуском устранена квадратичная перезапись тестовых доказательств (оценка 7.86/292.12 GiB суммарных записей для 4/24 h). Append evidence, компактный progress, итоговая сверка; 24/24 целевых теста.
- [x] PR #91: 8/8 CI, точное дерево принято в main de89c64, новый evidence path подтверждён в трёхцикловой приёмке.
- [x] Четырёхчасовой dispatch: run 46183066246, exact main de89c64, duration=four-hour, один запуск.
- [x] Первый четырёхчасовой прогон завершён: 16640 точных эффектов/receipts, 829 idle observations, cleanup PASS; итог FAIL Missing idle verification (циклы 22,109,154; 637/640 обязательных пар). Финальные ресурсные метрики не приняты.
- [x] Исправлена причина недостаточного запаса времени: 18 s refresh только в обычном managed контуре 1..4 каналов, TTL 30 s и критерии неизменны; 38 целевых тестов PASS.
- [ ] CI исправленной ревизии и повторный 4 h; суточный и реальные аккаунты остаются открытыми.

- [x] Новая append evidence схема прошла hosted mixed rehearsal: 312 точных эффектов, 24 idle, peak 273.15 MiB, cleanup PASS (141090456911). PR #91 пока 7/8 CI.
- [x] Broker quiescence: отмена/подтверждение завершения начатых dial до мутации; при неполной остановке мутация запрещена. Реальная TCP проверка и четыре сетевых регрессии PASS.
- [ ] Интеграция ограниченной live mutation с независимым оператором и непривилегированным контроллером; отдельная совместная приёмка.

Доказательства: docs/SAAS_QUIESCENT_DIAL_FENCE_20261128.md.

- [x] PR #92: observed-cohort CI PASS; Docker CI отказ на self-terminating marker (exec 137). Исправлен тестовый trigger: только exact owned worker exit 17, не OOM, подтверждённый BACKOFF; 8/8 целевых контрактов.
- [ ] CI исправленного стека #92 и последующей ревизии; ограниченная live mutation с непривилегированным контроллером не принята.

Доказательства первого отказа и исправления: docs/SAAS_FOUR_HOUR_VERIFICATION_MARGIN_20261129.md.

- [x] PR #94 mixed rehearsal PASS: 312/312 эффектов, 14 проверок на аккаунт, 18 idle, 253.696 s; CI 8/9. Отдельная Docker-проверка revoked receipts выявила отличающийся порядок online acknowledgement.
- [x] Уточнена точная сверка остановленных worker/central ledger без подмены delivery/UNKNOWN или критериев 4 h; 21/21 тестов.
- [ ] Повтор 4 h только после CI исправленной ревизии; исходный PR #94 не принят целиком.

- [x] Единый одноразовый lifetime брокера до первого heartbeat: direct/guarded/leased не могут обойти ожидание, внешняя остановка/отмена закрывают reader; 6 новых, 58 целевых, 1250 pytest, 4/4 реальных Linux сценария.
- [ ] CI отдельного кандидата single-admission lifetime; полный совместный live mutation ещё открыт.

Доказательства: docs/SAAS_SINGLE_ADMISSION_LIFETIME_20261129.md.

- [x] PR #94 exact e762320: 9/9 CI, mixed 312 effects, exact revoked receipts PASS; готов к согласованному повторному dispatch.
- [x] Отдельные каналы live mutation: broker quiescence + controller request, durable operator intent, независимое readback контроллера, ADOPTED; 9/9 Linux contracts, 3/3 повторных actual TLS, 1250 pytest.
- [ ] Hosted CI нового live mutation кандидата, совместная аварийная приёмка с внешним cgroup retirement и отказом оператора.

Доказательства: docs/SAAS_BOUND_LIVE_MUTATION_20261129.md.

- [x] PR #95 7/7 CI, exact tree main 8b7d36f; PR #96 7/7 CI, совместная live mutation с настоящими TLS и отдельными процессами подтверждена hosted.
- [x] Повтор 4 h: run 46251682309, exact 9d89584, выполняется с 10:19:42 UTC 29.11.2026; итог не получен.
- [x] Оба аварийных режима фактического SIGKILL mutation worker до/после применения: IN_FLIGHT current/replacement, отказ adoption, прекращение heartbeat, независимая остановка точных дочерних процессов; 6/6 повторных Linux испытаний, 1250 pytest.
- [ ] Hosted joint delegated cgroup acceptance обоих live fault сценариев, exact CI; отказ самого внешнего supervisor и физическая потеря хоста остаются отдельными границами.

Доказательства: docs/SAAS_LIVE_OPERATOR_CRASH_COHORT_20261129.md.

- [x] Исправленный #97 exact 5947220: четыре hosted совместных cgroup-сценария PASS, включая SIGKILL до/после mutation; recursive empty, durable RETIRED, service removed (141318478115).
- [x] Добавлен отдельный тест гибели supervisor: exact pidfd, systemd KillMode=control-group, Restart=no; hosted результат ещё не получен, durable RETIRED после гибели supervisor не заявлен.
- [x] Stage 3: атомарная одноразовая привязка Telegram к User, 6 новых тестов, 26/26 целевых, 1256 pytest. Публичный onboarding не включён.
- [ ] Day soak: выделенная VM доступна, 3905 MiB RAM/20 GiB free, Docker отсутствует, 0 self-hosted runners; нужна отдельная авторизация подготовки гостя и принятый 4 h.
- [ ] Реальные тестовые аккаунты и согласие не предоставлены.

Доказательства: docs/SAAS_SUPERVISOR_LOSS_AND_ACCOUNT_LINK_20261129.md.

- [x] PR #97 (9/9) и #98 (7/7) объединены, exact tested tree main e190b75; пятый реальный hosted сценарий supervisor SIGKILL PASS, внешняя systemd остановка 3 pidfds; durable RETIRED после гибели не заявлен.
- [x] Docker 29.1.3 установлен по разрешению только в выделенной Ubuntu VM; cgroup2, ARM64, 3257 MiB available, 20 GiB free.
- [x] Суточный синтетический сертификат 48 h вместо 24 h, проверка запаса >=90000 s; 27 целевых, 1259 pytest, Spec Kit 8/8; критерии нагрузки неизменны.
- [ ] Гостевая ARM64 сборка и three-cycle rehearsal, затем day только после принятия 4 h и точного CI.

Доказательства: docs/SAAS_DAY_PREPARATION_20261129.md.

- [x] Native ARM64 образ e190b75 собран в гостевой VM, image f67045f8db0a, 19 GiB free / 3470 MiB available. Compose v2 установлен после обнаружения missing plugin; первая подготовка завершилась cleanup PASS, повторная трёхцикловая приёмка запущена.
- [x] Stage 3: одноразовая ссылка только из нового прямого личного сообщения, защита от forward/edit/wrong actor, /status только свои конфигурационные счётчики; 37/37 целевых, 1270 pytest.
- [ ] CI кандидатов #99 и private-account-command; завершение гостевого rehearsal, 4 h result, day dispatch и реальные аккаунты.

Доказательства: docs/SAAS_PRIVATE_ACCOUNT_COMMAND_20261129.md.

- [x] Guest TLS mount исправлен для UMask 0077; реальная загрузка cert/key от UID65532 PASS, точный ARM64 образ b0128ec, initial 4+4 и mixed anchor подтверждены; краткий guest soak выполняется.
- [x] Совместный кандидат #99/#100: 41 целевой, 1271 pytest, Spec Kit 8/8.
- [ ] Итог guest soak, CI обоих PR и результат 4 h; day не запущен.

- [x] PR #99 8/8 и #100 6/6 объединены; exact main 9f7dc60. Guest ARM64 three-cycle PASS 312/312, 252.45 s, 270.16 MiB, 27 idle, 13 checks/tenant, нулевой idle growth, cleanup PASS.
- [x] Точный day image b1ea9cf90436 на принятом main собран в выделенной VM; 3442 MiB available/19 GiB free, контейнеров и томов нет. Day dispatch HOLD до принятия 4h.
- [x] Stage 3: отдельный trusted reserve_linked для уже привязанного User без дублирования учётки, прежние activation gates, 41 целевой тест.
- [ ] CI нового linked-user кандидата; web UI, реальная авторизация MAX и аккаунты остаются открытыми.

Доказательства: docs/SAAS_LINKED_USER_AND_DAY_READY_20261129.md.

- [x] PR #101 6/6 CI, exact main 5cf58a2.
- [x] Stage 3 bot-first proposal and native read-only account menu, 52 focused tests; separate protected MAX authorization surface retained, duplicate dashboard deferred as proposal, original source unchanged.
- [ ] CI menu candidate, integration into single managed shared poller, secure temporary MAX authorization and owner actions; no public bot yet.

Доказательства: docs/SAAS_BOT_FIRST_UI_20261129.md.

- [x] Повтор 4 h PASS: 16640/16640, 160 cycles, 640/640 окна, 14403.356 s, 303.27 MiB, 1265 idle, 796 проверок/tenant, cleanup PASS (46251682309).
- [x] PR #102 6/6, exact main ce82419; владелец согласовал bot-first + Mini App для авторизации, дублирующий веб-кабинет исключён из initial scope, оригинальный source сохранён.
- [x] Mini App: signed Telegram initData, exact actor/User/capsule, TTL 120 s, transactional one-use grant + replay prevention, 48 целевых тестов; browser launch denied.
- [ ] HTTPS Mini App, managed shared poller, isolated browser authorization lifetime, реальная MAX авторизация; суточный запуск готов, не инициирован.

Доказательства: docs/SAAS_MINIAPP_ADMISSION_20261129.md.

- [x] Суточный прогон запущен один раз: exact 9f7dc60, native ARM64, unit max2tg-day-run-9f7dc60.service, 2026-11-29 15:41:56 UTC; 4+4 initial и mixed anchor подтверждены, итог pending.
- [x] Mini App entry: opt-in WebApp button, HTTPS-only WSGI boundary, same-origin admission UI, 63 targeted Python + 4 Node tests, no browser authority.
- [ ] CI кандидата, реальная совместимость Telegram WebView, интеграция общего poller, изолированное окно MAX, фактическая авторизация.

Доказательства: docs/SAAS_MINIAPP_ENTRY_AND_DAY_START_20261129.md.

- [x] Mini App: атомарное создание ожидающей заявки, проверка состояния и отмена по исходному signed proof/grant, TTL <=120 s, повторное приглашение отзывает старую заявку; 67 targeted, 5 Node, 1321 pytest.
- [ ] Hosted CI; реальная browser lifetime/isolated owner, общий poller, Telegram WebView и MAX acceptance.
- [ ] Day soak active, 584 emitted/582 effects sampled, final=false; итог не заявлен.

Доказательства: docs/SAAS_MINIAPP_REQUEST_LIFETIME_20261129.md.

- [x] Stage 3: opt-in account UI в единственном SharedGatewayRuntime poller, общий API budget, приватные меню/claim/Mini App, checkpoint before side effects, bounded best-effort response; 57 targeted, 1335 full + отдельный timeout, Node 5/5.
- [ ] Hosted CI, isolated transport wiring / deployment and actual isolated browser authorization remain open; no public bot.
- [ ] Day soak active: 832/832 observed effects, final=false.

Доказательства: docs/SAAS_MANAGED_ACCOUNT_UI_20261129.md.

- [x] PR #103–106 26/26 hosted CI, exact trees merged main 024db0a.
- [x] WindowOwner: exact single-use reservation, monotonic bound, durable STOPPING/RETIRED, failed teardown blocks reuse; 53 focused, 1341 pytest, Node 5/5.
- [ ] Real browser prerequisite HOLD: local Chromium/Firefox sandbox failure; hosted isolated synthetic browser workflow added, result pending. No sandbox bypass. Actual browser/worker exclusion integration, secure window transport and MAX login remain open.
- [ ] Day soak running, 2912/2912 effects sampled, final=false.

Доказательства: docs/SAAS_AUTH_WINDOW_OWNER_20261129.md.

- [x] Window reservation: durable activation fence, exact worker ACL + real exclusive worker.lock held, 67 targeted.
- [ ] Browser prerequisite HOLD: first hosted run failed with masked primary error; corrected diagnostics and direct binary, no sandbox bypass. Exact corrected hosted CI required.
- [ ] Day active, 4328/4328 sampled, final=false.

- [x] Hosted Chromium sandbox prerequisite PASS ea9f4f9 (46287349229); two fresh profiles, actual PNG, synthetic input and normal closes.
- [x] Synthetic cross-profile preview and one-use click PASS ca0f78d (46287644866); Node 7/7, no production relay or actual MAX login.
- [ ] Real auth-window runtime, independent retirement, authenticated display and real Telegram/MАX acceptance; latest full CI pending. Day unchanged.

- [x] Synthetic reserved browser lifecycle normal/cancel PASS (9ce0a87, 46288519344): actual SQLite grant/worker fence, real two sandboxed profiles, verified no residual live processes, durable RETIRED. 1346 pytest, 58 focused, Node 7/7.
- [ ] Full exact CI #107/#108, independent crash/expiry and production authorization window/Telegram WebView, no live credentials. Day unchanged.

Evidence: docs/SAAS_RESERVED_BROWSER_LIFECYCLE_20261129.md.

- [x] #107 seven hosted checks PASS, exact merge main 276237c; #108 retargeted main.
- [x] Synthetic controller-crash containment d30d69d (46289564366): normal/cancel PASS, 33 live descendants, 34 observed pidfds exited, RESERVED activation BLOCKED.
- [ ] Full CI #108/#109; independent deadline and authenticated production browser transport, real MAX/Telegram acceptance.

Evidence: docs/SAAS_BROWSER_CRASH_CONTAINMENT_20261129.md.

- [x] #108–109 14/14 hosted checks PASS, main 666bbbb exact trees.
- [x] Synthetic absolute browser deadline PASS a5a4707 (46292014081): stalled controller, 0.063 s expiry-to-init-exit, 33 observed descendants exited, RESERVED activation BLOCKED; 1355 pytest, 42 focused, Node 7/7.
- [ ] Authenticated production display transport, actual isolated launch and MAX/Telegram acceptance; full exact CI #110 pending.

Evidence: docs/SAAS_BROWSER_HARD_DEADLINE_20261129.md.

- [x] #110 7/7 hosted CI, exact main cf044e0.
- [x] Authenticated window reservation projection and cancel/retirement UI (#111 bfc6209), 60 focused, 9 Node.
- [ ] Final hosted CI; actual browser display transport and real MAX/Telegram acceptance.
- [ ] Day near completion: 97824/97824 sampled, final=false, no final acceptance yet.

Evidence: docs/SAAS_AUTHENTICATED_WINDOW_STATUS_20261130.md.

- [x] Signed synthetic browser preview in actual separate Chromium profile PASS (682f024, 46449263113), exact grant/proof/reservation checked per read, cancel denial, 1358 pytest, 61 focused, Node 10/10.
- [ ] Full CI #111/#112, production authorization approach and actual Telegram client integration; no real MAX credentials or public endpoint.
- [ ] Day active 98384/98384 observed effects, final=false.

Evidence: docs/SAAS_BOUND_SYNTHETIC_PREVIEW_20261130.md.

- [x] Private identity-only client pilot prepared; 40 focused including real loopback HTTP, no MAX input/worker, one exact test bot/participant.
- [ ] HOLD actual client: dedicated consenting test bot/participant + private token + approved HTTPS proxy + exact CI + explicit go.
- [ ] Day active 98864/98864 sampled, final=false.

Evidence: docs/SAAS_PRIVATE_WEBVIEW_PILOT_20261130.md.

- [x] Synthetic 24h day soak PASS exact 9f7dc60: 99840/99840, 960 cycles, 86404.69 s, cleanup 0 containers/volumes. Evidence docs/SAAS_DAY_ACCEPTANCE_20261130.md.
- [x] #111/#112 14/14 hosted checks PASS, exact main bae87c3. #113 retargeted; new test bot deferred by owner.
- [x] Mini App backup/restore admission fence, explicit offline revocation preserving replay history, old clean anchor negative test; 37 targeted. Full candidate CI pending. Evidence docs/SAAS_MINIAPP_RECOVERY_FENCE_20261130.md.
- [ ] Actual iPhone pilot and real MAX account acceptance deferred; no production deployment.
