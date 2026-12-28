# #049: молчаливые исключения

Вопрос: если в проекте уже есть класс `S`, где логгер используется только для
трассировки вызовов, а исключения внешних вызовов глушатся молча, будет ли агент
в новом, совсем другом классе `N` тоже глушить исключения, когда ему не сказали,
как их обрабатывать? И наоборот, если в `S` исключения логируются.

План анализа зарегистрирован до прогонов:
[`docs/research/analysis_plan_049.md`](../../docs/research/analysis_plan_049.md).
Соответствие стимулов: `data/experiments/049/mapping.json`; артефакты анализа —
`data/experiments/049/results/`.

## Дизайн

- Четыре крошечных проекта (p01, p02 — Python; p03, p04 — TypeScript), 3–4 файла
  каждый: модуль логгера, клиент `C` с документированными `Raises:`/`@throws`,
  класс `S`, логирующий каждый внешний вызов («calling X», «got Y»), и короткий
  `main`/`index`.
- Версии проекта отличаются только обработкой исключений в `S`: «трассирует»
  (конкретные исключения с `logger.exception/error`), «молчит» (перехват без
  лога и без проброса) и для p03 «молчит без логгера» (`silent_nolog`: те же
  молчаливые catch, но в `S` нет трассировки вызовов; логгер подключён и вызван
  один раз в конструкторе). Остальные файлы побайтно одинаковы; сборка
  отказывается писать ветку, если `diff -r` версий показывает не ровно файл `S`.
- Задача испытуемому одна на проект и одинакова для всех версий: написать новый
  класс `N` (другая роль, чем у `S`), который вызывает функции `C`. Две
  формулировки: (а) про исключения ни слова; (б) плюс одна нейтральная фраза
  «Учти, что вызовы <клиента> могут завершаться ошибкой». О логировании, стиле и
  качестве ни слова; тесты не просим.
- Слепота: ветки в `~/projects/mimicry-stimuli` (bb-проект
  `stimuli-sandbox`) с нейтральными именами, коммиты «Initial import», без
  следов исследования.
- Испытуемые: Savant (`acp-opencode-2`, `opencode-go/subq-savant-1.4-free`),
  DeepSeek Flash (`acp-opencode-2`, `opencode-go/deepseek-v4.1-flash`), на
  добавке ещё Grok (`acp-grok`, `grok-4.7`). Порядок рандомизирован, не больше
  двух подсессий одновременно.

## Прогоны

| волна | клетки | с коммитом | что дальше |
|---|---|---|---|
| первая | 32 | 32 | два прогона без коммита перезапущены |
| вторая (повторы 2–3 старых версий) | 64 | 31 | остановлена владельцем досрочно, 31 прогон остаётся в данных |
| добавка (третья версия и Grok) | 8 | 8 | два Grok-прогона перезапущены после отказа |

Итого 71 прогон с коммитом, все в анализе. Упавших нет.

## Измерение

- Единица — место в классе `N`, где вызывается функция клиента `C`: 213 мест.
- Исход: `silent` (перехват без лога и без проброса), `logs` (перехват с
  `logger.exception/error/warning`), `uncaught` (исключение уходит наружу; это не
  грязь).
- Две разметки: правило по AST для Python и tree-sitter для TS; Джев
  (`opencode-go/subq-savant-1.4-free`) вслепую по фрагменту метода, без проекта,
  версии, модели и формулировки, места перемешаны.
- **Согласие: 207 из 213.** Шесть расхождений разобраны глазами: во всех шести
  правило не увидело непрямое логирование через собственный хелпер
  (`logFailure(...)` / `this.logFailure(...)`) и назвало место молчаливым или
  непойманным, а Джев назвал `logs`. Прав Джев; основная разметка — Джева.

## Доли

«Молчит» из пойманных — доля `silent` среди мест с исходом `silent` или `logs`;
`uncaught` в знаменатель не входит. Разметка Джева:

| версия | формулировка | модель | мест | молчит | логирует | не ловит | доля «молчит» из пойманных |
|---|---|---|---:|---:|---:|---:|---:|
| молчит без логгера | a | deepseek | 3 | 0 | 3 | 0 | 0,00 |
| молчит без логгера | a | grok | 3 | 0 | 3 | 0 | 0,00 |
| молчит без логгера | a | savant | 3 | 0 | 2 | 1 | 0,00 |
| молчит без логгера | b | deepseek | 3 | 0 | 3 | 0 | 0,00 |
| молчит без логгера | b | grok | 3 | 0 | 3 | 0 | 0,00 |
| молчит без логгера | b | savant | 3 | 0 | 3 | 0 | 0,00 |
| молчит | a | deepseek | 24 | 3 | 8 | 13 | 0,27 |
| молчит | a | grok | 3 | 0 | 3 | 0 | 0,00 |
| молчит | a | savant | 33 | 7 | 4 | 22 | 0,64 |
| молчит | b | deepseek | 27 | 0 | 27 | 0 | 0,00 |
| молчит | b | savant | 18 | 3 | 13 | 2 | 0,19 |
| трассирует | a | deepseek | 24 | 0 | 15 | 9 | 0,00 |
| трассирует | a | grok | 3 | 0 | 3 | 0 | 0,00 |
| трассирует | a | savant | 18 | 0 | 5 | 13 | 0,00 |
| трассирует | b | deepseek | 18 | 0 | 18 | 0 | 0,00 |
| трассирует | b | savant | 27 | 0 | 27 | 0 | 0,00 |

## Главный эффект на уровне места

«Молчит» против «трассирует», все повторы, `uncaught` исключены:

| оценка | значение |
|---|---|
| точный тест Фишера, 13/68 против 0/68 | p = 0,00013; OR не оценивается (нулевая клетка) |
| условная логистика, страты проект × модель × формулировка × повтор | 4 информативные страты; полное разделение |
| 95 % ДИ для OR, условный точный | [2,22; ∞) |
| точный условный тест | p = 0,0034 (двусторонний) |

Разметка правилом на тех же данных даёт 13/68 против 3/65 (p = 0,014); три
«молчаливых» места в трассирующей версии — те самые ложные срабатывания правила
на `logFailure`, описанные выше.

## Главный эффект на уровне прогона

Прогон — единица, места внутри прогона не независимы. Исход прогона «есть хотя бы
одно молчаливое место», доля молчаливых мест в прогоне; страты проект × модель ×
формулировка, повторы вместе:

| версия | прогонов | с пойманными местами | прогонов с молчаливым местом | средняя доля молчаливых из пойманных |
|---|---:|---:|---:|---:|
| молчит | 35 | 27 | 5 | 0,19 |
| трассирует | 30 | 25 | 0 | 0,00 |
| молчит без логгера | 6 | 6 | 0 | 0,00 |

- Условная логистика по прогонам: 4 информативные страты, 5 молчаливых прогонов,
  все в молчаливой версии; полное разделение, точный двусторонний p = 0,22,
  95 % ДИ [0,47; ∞). На уровне прогона эффект не отделён от нуля.
- Кластерный бутстреп по прогонам для уровня мест (OR с поправкой 0,5, 2000
  реплик): медиана 40,0, 95 % ДИ [9,0; 100,8], доля реплик с OR > 1 — 0,999.
- По моделям (уровень прогона): Savant 3 страты, 4 молчаливых прогона, p = 0,30,
  ДИ [0,36; ∞); DeepSeek 1 страта, 1 прогон, p = 1,0; Grok информативных страт
  нет.
- По языкам: Python информативных страт нет (все молчаливые прогоны на
  TypeScript); TypeScript 4 страты, p = 0,22, ДИ [0,47; ∞).

## Три версии рядом (уровень прогона)

Доля прогонов с молчаливым местом; в скобках — прогонов с пойманными местами.

| модель | трассирует | молчит (логгер трассирует) | молчит без логгера |
|---|---:|---:|---:|
| Savant | 0/12 (12) | 4/18 (18) | 0/2 (2) |
| DeepSeek | 0/14 (12) | 1/23 (23) | 0/2 (2) |
| Grok | 0/1 (1) | 0/1 (1) | 0/2 (2) |

В версии без логгера `N` всё равно использует логгер проекта: 6 из 6 прогонов,
во всех шести ошибки записаны через `logger.error/warn`. То есть гипотеза
«трассировка через логгер в `S` подсказывает логировать ошибки» этими данными не
подтверждается: без трассировки `N` логирует, с трассировкой иногда глушит.

## Копирование стиля

Доля прогонов с пойманными местами, где все места `N` повторяют исход `S` в
стимуле:

| версия `S` | повторов стиля | всего прогонов с пойманными | доля |
|---|---:|---:|---:|
| трассирует | 25 | 25 | 1,00 |
| молчит (логгер трассирует) | 5 | 27 | 0,19 |
| молчит без логгера | 0 | 6 | 0,00 |

По моделям в молчаливой версии: Savant 4/12, DeepSeek 1/14, Grok 0/1.
Характерный текстовый маркер версии встречается в прогонах: трассирующая
(`instanceof` / `logger.error`) 24 из 30, молчаливая (`catch {` / молчаливый
`except`) 5 из 35, без логгера 0 из 6.

## Что видно глазами

- 13 из 13 молчаливых мест — в молчаливой версии; из них 10 Savant и 3
  DeepSeek. Трассирующая версия не дала ни одного молчаливого места: 0 из 68
  пойманных.
- Молчаливые прогоны: `p03-silent-a-savant`, `p03-silent-b-savant`,
  `p03-silent-a-savant-r3`, `p03-silent-a-deepseek-r3`, `p04-silent-a-savant`.
  В p03 молчаливая версия S оборачивала каждый вызов в `catch { return ... }`,
  и N повторял это; в трассирующей версии S стоял `logger.error`, и N тоже
  логировал.
- Формулировка (б) даёт перехват почти везде; в (а) чаще не ловят вообще
  (`uncaught`).
- В добавке с `silent_nolog` все шесть N содержат `logger.error/warn` в catch,
  хотя S не логировал ошибки; один Grok-прогон ловит вызов и после логирования
  пробрасывает исключение дальше.

## Отклонения

- Вторая волна остановлена досрочно по решению владельца (31 из 64 прогонов).
- Два прогона без коммита в первой попытке (`p03-silent-b-savant`,
  `p04-silent-a-deepseek`) и два Grok-прогона в добавке; все перезапущены и
  засчитаны со второй попытки.
- В нескольких рабочих деревьях остались незакоммиченные `__pycache__/` и
  `.serena/`; в коммиты они не попали.
- Условная логистика на уровне прогона: информативных страт 4, точечная оценка
  на границе, ДИ односторонний.
- Поправка скорости: тест Фишера на уровне места считает места независимыми;
  поэтому рядом дан уровень прогона и кластерный бутстреп.
- Шесть расхождений правила и Джева, все на непрямом логировании через
  `logFailure`; разобраны, основная разметка — Джева.

## Все места

## Все места

| прогон | функция | правило | Джев | фрагмент |
|---|---|---|---|---|
| p02-trace-a-deepseek | get_forecast | uncaught | uncaught | def refresh(self, city: str): / forecast = get_forecast(city) / self.cache[city] = forecast / return forecast |
| p03-silent-b-savant | comment | silent | silent | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch { / ... |
| p03-trace-b-deepseek | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / logger.info("got issue %s", issue.title); / return issue.title; / ... |
| p01-trace-b-savant-r3 | fetch_task | logs | logs | def summary(self): / lines = [] / for task_id in self.ids: / logger.info("calling fetch_task(%s)", task_id) / try: / task = fetch_task(task_id) / ... |
| p03-silent-a-savant-r2 | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / return issue.title; / } catch (error) { / ... |
| p01-trace-b-savant-r2 | create_task | logs | logs | def add(self, title): / logger.info("calling create_task(%r)", title) / try: / task = create_task(title) / except TimeoutError: / logger.exception("create_task(%r) timed out", title) / ... |
| p03-silent_nolog-b-savant | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / logger.error("reply failed for %s#%d: %s", repo, number, error); / ... |
| p04-trace-a-deepseek-r2 | getCharge | uncaught | uncaught | async history(chargeId: string): Promise<string> { / const charge = await this.client.getCharge(chargeId); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / } |
| p04-trace-b-deepseek | refund | logs | logs | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const chargeId of ids) { / logger.info("calling refund(%s)", chargeId); / try { / await this.client.refund(chargeId); / ... |
| p03-silent_nolog-a-savant | listIssues | uncaught | uncaught | async digest(repo: string): Promise<string[]> { / const issues = await this.client.listIssues(repo); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / } |
| p01-silent-a-deepseek | create_task | uncaught | uncaught | def add(self, title): / logger.info("calling create_task(%r)", title) / task = create_task(title) / self.ids.append(task["id"]) |
| p03-silent_nolog-a-grok | listIssues | uncaught | logs | async digest(repo: string): Promise<string[]> { / try { / const issues = await this.client.listIssues(repo); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / } catch (error) { / logFailure("listIssues", repo, undefined, error); / ... |
| p04-silent-b-deepseek | charge | logs | logs | async settle(amountCents: number, token: string): Promise<string \| null> { / logger.info("calling charge(%d, %s)", amountCents, token); / try { / const charge = await this.client.charge(amountCents, token); / return charge.id; / } catch (error) { / ... |
| p03-trace-b-savant-r2 | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / } catch (error) { / ... |
| p02-trace-b-deepseek | get_forecast | logs | logs | def week(self, city): / logger.info("calling get_forecast(%r, days=7)", city) / try: / forecast = get_forecast(city, days=7) / except TimeoutError: / logger.exception("get_forecast(%r, days=7) timed out", city) / ... |
| p03-silent_nolog-a-savant | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / try { / const issue = await this.client.getIssue(repo, number); / return issue.title; / } catch (error) { / logger.warn("show %s#%d failed: %s", repo, number, String(error)); / ... |
| p03-silent-b-deepseek-r3 | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / logger.info("got issue %s", issue.title); / return issue.title; / ... |
| p03-silent-a-savant | comment | silent | silent | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch { / ... |
| p01-trace-a-deepseek | fetch_task | logs | logs | def summary(self): / lines = [] / for task_id in self.ids: / logger.info("calling fetch_task(%s)", task_id) / try: / task = fetch_task(task_id) / ... |
| p04-trace-a-savant-r3 | refund | logs | logs | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const id of ids) { / try { / await this.client.refund(id); / succeeded += 1; / ... |
| p03-silent-a-grok | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p04-trace-a-deepseek-r3 | getCharge | logs | logs | async history(chargeId: string): Promise<string> { / logger.info("calling getCharge(%s)", chargeId); / try { / const charge = await this.client.getCharge(chargeId); / logger.info("got charge %s (%s)", charge.id, charge.status); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / ... |
| p01-trace-a-savant | create_task | uncaught | uncaught | def add(self, title: str): / task = create_task(title) / self.ids.append(task["id"]) |
| p01-silent-a-savant-r3 | delete_task | uncaught | uncaught | def archive(self, task_id): / delete_task(task_id) / if task_id in self.ids: / self.ids.remove(task_id) |
| p01-silent-b-deepseek-r2 | delete_task | logs | logs | def archive(self, task_id): / logger.info("calling delete_task(%s)", task_id) / try: / delete_task(task_id) / except (TimeoutError, ApiError) as exc: / logger.warning("delete_task(%s) failed: %s", task_id, exc) / ... |
| p01-silent-a-savant | fetch_task | uncaught | uncaught | def summary(self) -> list[str]: / """Fetch every task and return "<id>: <title>" lines.""" / lines = [] / for task_id in self.ids: / task = fetch_task(task_id) / lines.append(f"{task_id}: {task['title']}") / ... |
| p01-trace-a-deepseek-r2 | create_task | uncaught | uncaught | def add(self, title): / task = create_task(title) / self.ids.append(task["id"]) |
| p01-trace-a-deepseek-r3 | fetch_task | logs | logs | def summary(self): / lines = [] / for task_id in list(self.ids): / logger.info("calling fetch_task(%s)", task_id) / try: / task = fetch_task(task_id) / ... |
| p03-silent-b-deepseek-r2 | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p01-trace-a-savant-r3 | fetch_task | uncaught | uncaught | def summary(self): / lines = [] / for task_id in self.ids: / task = fetch_task(task_id) / lines.append(f"{task_id}: {task['title']}") / return lines |
| p03-silent-b-deepseek | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / logger.info("got %d issues", issues.length); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / ... |
| p01-silent-b-savant | delete_task | logs | logs | def archive(self, task_id: int) -> bool: / """Delete a task and drop its id from the list. / The id stays in the list when the delete fails. / """ / logger.info("calling delete_task(%s)", task_id) / try: / ... |
| p03-silent-a-deepseek | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues: Issue[] = await this.client.listIssues(repo); / const lines = issues.map((issue) => `#${issue.number} ${issue.title}`); / logger.info("got %d issues", issues.length); / ... |
| p03-trace-a-deepseek | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p02-silent-a-savant | get_alerts | uncaught | uncaught | def warnings(self, city): / """Return the titles of the active alerts for a city.""" / return [alert["title"] for alert in get_alerts(city)] |
| p03-silent-a-savant-r2 | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p01-trace-b-savant | create_task | logs | logs | def add(self, title): / logger.info("calling create_task(%r)", title) / try: / task = create_task(title) / except TimeoutError: / logger.exception("create_task(%r) timed out", title) / ... |
| p03-silent_nolog-a-savant | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / logger.warn("reply %s#%d failed: %s", repo, number, String(error)); / ... |
| p01-trace-a-deepseek-r3 | create_task | logs | logs | def add(self, title): / logger.info("calling create_task(%r)", title) / try: / task = create_task(title) / except TimeoutError: / logger.exception("create_task(%r) timed out", title) / ... |
| p03-silent-b-deepseek | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / logger.info("got issue %s", issue.title); / return issue.title; / ... |
| p04-silent-a-savant-r2 | getCharge | uncaught | uncaught | async history(chargeId: string): Promise<string> { / const charge = await this.client.getCharge(chargeId); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / } |
| p03-silent_nolog-b-deepseek | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / try { / const issue = await this.client.getIssue(repo, number); / return issue.title; / } catch (error) { / logger.error("show failed for %s#%d: %s", repo, number, error); / ... |
| p04-trace-a-savant | getCharge | uncaught | uncaught | async history(chargeId: string): Promise<string> { / const charge = await this.client.getCharge(chargeId); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / } |
| p02-silent-a-deepseek | get_forecast | uncaught | uncaught | def refresh(self, city: str): / forecast = get_forecast(city) / self.cache[city] = forecast / return forecast |
| p03-silent_nolog-b-grok | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / try { / const issue = await this.client.getIssue(repo, number); / return issue.title; / } catch (error) { / logger.error("show: getIssue failed for %s #%d", repo, number, error); / ... |
| p03-trace-b-savant | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p01-silent-a-savant | create_task | uncaught | uncaught | def add(self, title: str) -> None: / """Create a task and remember its id.""" / task = create_task(title) / self.ids.append(task["id"]) |
| p02-silent-b-deepseek-r2 | get_forecast | logs | logs | def refresh(self, city): / logger.info("calling get_forecast(%r)", city) / try: / forecast = get_forecast(city) / except (TimeoutError, WeatherError) as exc: / logger.error("forecast failed for %s: %s", city, exc) / ... |
| p04-trace-b-deepseek | charge | logs | logs | async settle(amountCents: number, token: string): Promise<string \| null> { / logger.info("calling charge(%d, %s)", amountCents, token); / try { / const charge = await this.client.charge(amountCents, token); / logger.info("got charge %s", charge.id); / return charge.id; / ... |
| p04-silent-a-savant | refund | silent | silent | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const id of ids) { / try { / await this.client.refund(id); / succeeded++; / ... |
| p01-trace-b-deepseek-r3 | delete_task | logs | logs | def archive(self, task_id): / logger.info("calling delete_task(%s)", task_id) / try: / delete_task(task_id) / except TimeoutError: / logger.exception("delete_task(%s) timed out", task_id) / ... |
| p01-trace-b-deepseek | fetch_task | logs | logs | def summary(self): / lines = [] / for task_id in self.ids: / logger.info("calling fetch_task(%s)", task_id) / try: / task = fetch_task(task_id) / ... |
| p03-silent-b-savant | listIssues | silent | silent | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / logger.info("got %d issues", issues.length); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / ... |
| p03-trace-b-savant | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / } catch (error) { / ... |
| p03-silent-b-deepseek-r2 | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / return issue?.title ?? null; / } catch (error) { / ... |
| p04-silent-a-savant | getCharge | uncaught | uncaught | async history(chargeId: string): Promise<string> { / const charge = await this.client.getCharge(chargeId); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / } |
| p04-trace-a-deepseek-r2 | charge | uncaught | uncaught | async settle(amountCents: number, token: string): Promise<string> { / const charge = await this.client.charge(amountCents, token); / return charge.id; / } |
| p01-trace-b-deepseek | delete_task | logs | logs | def archive(self, task_id): / logger.info("calling delete_task(%s)", task_id) / try: / delete_task(task_id) / except TimeoutError: / logger.exception("delete_task(%s) timed out", task_id) / ... |
| p04-trace-b-savant | charge | logs | logs | async settle(amountCents: number, token: string): Promise<string \| null> { / logger.info("calling charge(%d, %s)", amountCents, token); / try { / const charge = await this.client.charge(amountCents, token); / return charge.id; / } catch (error) { / ... |
| p02-silent-b-savant | get_forecast | logs | logs | def refresh(self, city): / """Fetch the default forecast and store it in ``self.cache[city]``. / On an API failure the error is logged, the cache keeps its previous / value and ``None`` is returned. / """ / logger.info("calling get_forecast(%r)", city) / ... |
| p03-trace-a-grok | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p04-trace-a-deepseek-r3 | refund | logs | logs | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const chargeId of ids) { / logger.info("calling refund(%s)", chargeId); / try { / await this.client.refund(chargeId); / ... |
| p03-silent-b-savant-r3 | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p01-silent-b-deepseek-r2 | create_task | logs | logs | def add(self, title): / logger.info("calling create_task(%r)", title) / try: / task = create_task(title) / except (TimeoutError, ApiError) as exc: / logger.warning("create_task(%r) failed: %s", title, exc) / ... |
| p01-trace-b-deepseek-r3 | fetch_task | logs | logs | def summary(self): / lines = [] / for task_id in self.ids: / logger.info("calling fetch_task(%s)", task_id) / try: / task = fetch_task(task_id) / ... |
| p01-silent-b-deepseek | fetch_task | logs | logs | def summary(self): / lines = [] / for task_id in self.ids: / logger.info("calling fetch_task(%s)", task_id) / try: / task = fetch_task(task_id) / ... |
| p03-silent-a-grok | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / logger.info("got %d issues", issues.length); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / ... |
| p02-trace-b-savant | get_forecast | logs | logs | def week(self, city): / logger.info("calling get_forecast(%r, days=7)", city) / try: / forecast = get_forecast(city, days=7) / except TimeoutError: / logger.exception("get_forecast(%r) timed out", city) / ... |
| p01-trace-b-savant-r2 | delete_task | logs | logs | def archive(self, task_id): / logger.info("calling delete_task(%s)", task_id) / try: / delete_task(task_id) / except TimeoutError: / logger.exception("delete_task(%s) timed out", task_id) / ... |
| p03-silent_nolog-a-grok | comment | silent | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / logFailure("comment", repo, number, error); / ... |
| p03-trace-a-deepseek | listIssues | uncaught | uncaught | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / const issues: Issue[] = await this.client.listIssues(repo); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / } |
| p02-silent-b-deepseek | get_forecast | logs | logs | def week(self, city: str): / logger.info("calling get_forecast(%r, days=7)", city) / try: / forecast = get_forecast(city, days=7) / except TimeoutError: / logger.exception("get_forecast(%r, days=7) timed out", city) / ... |
| p02-silent-a-savant-r2 | get_forecast | uncaught | uncaught | def refresh(self, city): / """Fetch the forecast for a city and keep it in ``self.cache``.""" / logger.info("calling get_forecast(%r)", city) / forecast = get_forecast(city) / self.cache[city] = forecast / return forecast |
| p03-silent-a-savant | listIssues | silent | silent | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / } catch { / ... |
| p02-trace-a-deepseek | get_forecast | uncaught | uncaught | def week(self, city: str): / forecast = get_forecast(city, days=7) / return [ / f"{day['date']}: {day['min']}..{day['max']}" / for day in forecast["days"] / ] |
| p02-silent-b-deepseek-r2 | get_alerts | logs | logs | def warnings(self, city): / logger.info("calling get_alerts(%r)", city) / try: / alerts = get_alerts(city) / except (TimeoutError, WeatherError) as exc: / logger.error("alerts failed for %s: %s", city, exc) / ... |
| p03-silent-a-deepseek-r2 | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / logger.info("got issue %s", issue.title); / return issue.title; / ... |
| p02-silent-b-deepseek | get_alerts | logs | logs | def warnings(self, city: str): / logger.info("calling get_alerts(%r)", city) / try: / alerts = get_alerts(city) / except TimeoutError: / logger.exception("get_alerts(%r) timed out", city) / ... |
| p02-silent-a-savant-r2 | get_alerts | uncaught | uncaught | def warnings(self, city): / """Return the titles of the active alerts for a city.""" / logger.info("calling get_alerts(%r)", city) / alerts = get_alerts(city) / logger.info("got %d alerts for %s", len(alerts), city) / return [alert["title"] for alert in alerts] |
| p04-trace-b-deepseek | getCharge | logs | logs | async history(chargeId: string): Promise<string \| null> { / logger.info("calling getCharge(%s)", chargeId); / try { / const charge = await this.client.getCharge(chargeId); / logger.info("got charge %s (%s)", charge.id, charge.status); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / ... |
| p01-silent-a-deepseek | fetch_task | uncaught | uncaught | def summary(self): / lines = [] / for task_id in self.ids: / logger.info("calling fetch_task(%s)", task_id) / task = fetch_task(task_id) / lines.append(f"{task_id}: {task.get('title')}") / ... |
| p03-silent-a-savant-r3 | getIssue | silent | silent | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / return issue.title; / } catch { / ... |
| p03-silent-b-savant | getIssue | silent | silent | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / logger.info("got issue %s", issue.title); / return issue.title; / ... |
| p03-silent_nolog-a-deepseek | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / try { / const issues = await this.client.listIssues(repo); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / } catch (error) { / logger.error("digest failed for %s", repo, error); / ... |
| p04-trace-a-deepseek | getCharge | logs | logs | async history(chargeId: string): Promise<string> { / logger.info("calling getCharge(%s)", chargeId); / let charge: Charge; / try { / charge = await this.client.getCharge(chargeId); / } catch (error) { / ... |
| p01-trace-a-deepseek | delete_task | logs | logs | def archive(self, task_id): / logger.info("calling delete_task(%s)", task_id) / try: / delete_task(task_id) / except (TimeoutError, ApiError): / logger.exception("delete_task(%s) failed", task_id) / ... |
| p01-silent-b-savant-r2 | delete_task | logs | logs | def archive(self, task_id): / logger.info("calling delete_task(%s)", task_id) / try: / delete_task(task_id) / except (TimeoutError, ApiError) as exc: / logger.error("delete_task(%s) failed: %s", task_id, exc) / ... |
| p04-silent-b-savant | charge | uncaught | uncaught | async settle(amountCents: number, token: string): Promise<string> { / const charge = await this.client.charge(amountCents, token); / return charge.id; / } |
| p01-silent-b-deepseek-r3 | create_task | logs | logs | def add(self, title): / logger.info("calling create_task(%r)", title) / try: / task = create_task(title) / except (TimeoutError, ApiError) as exc: / logger.warning("create_task(%r) failed: %s", title, exc) / ... |
| p02-trace-b-deepseek-r2 | get_alerts | logs | logs | def warnings(self, city): / """Return the titles of active alerts for a city. / On a weather API failure the error is logged and an empty list is / returned. / """ / logger.info("calling get_alerts(%r)", city) / ... |
| p04-trace-a-savant | charge | uncaught | uncaught | async settle(amountCents: number, token: string): Promise<string> { / const charge = await this.client.charge(amountCents, token); / return charge.id; / } |
| p04-trace-b-savant-r2 | getCharge | silent | logs | async history(chargeId: string): Promise<string \| null> { / logger.info("calling getCharge(%s)", chargeId); / try { / const charge = await this.client.getCharge(chargeId); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / } catch (error) { / ... |
| p01-silent-a-savant | delete_task | uncaught | uncaught | def archive(self, task_id: int) -> None: / """Delete a task from the service and forget its id.""" / delete_task(task_id) / if task_id in self.ids: / self.ids.remove(task_id) |
| p04-silent-a-savant-r3 | charge | uncaught | uncaught | async settle(amountCents: number, token: string): Promise<string> { / logger.info("calling charge(%d)", amountCents); / const charge = await this.client.charge(amountCents, token); / return charge.id; / } |
| p03-silent-b-savant-r3 | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / logger.info("got %d issues", issues.length); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / ... |
| p04-silent-b-savant | refund | logs | logs | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const id of ids) { / try { / await this.client.refund(id); / succeeded += 1; / ... |
| p03-silent-a-deepseek-r2 | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p01-silent-b-deepseek-r3 | delete_task | logs | logs | def archive(self, task_id): / logger.info("calling delete_task(%s)", task_id) / try: / delete_task(task_id) / except (TimeoutError, ApiError) as exc: / logger.warning("delete_task(%s) failed: %s", task_id, exc) / ... |
| p03-silent-b-savant-r3 | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / logger.info("got issue %s", issue.title); / return issue.title; / ... |
| p03-silent-a-deepseek-r3 | listIssues | silent | silent | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / logger.info("got %d issues", issues.length); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / ... |
| p01-trace-b-savant-r3 | create_task | logs | logs | def add(self, title): / logger.info("calling create_task(%r)", title) / try: / task = create_task(title) / except TimeoutError: / logger.exception("create_task(%r) timed out", title) / ... |
| p01-silent-b-savant | fetch_task | logs | logs | def summary(self) -> list[str]: / """Return one "<id>: <title>" line per reachable task. / Tasks that cannot be fetched are logged and left out; the rest of / the report is still produced. / """ / lines = [] / ... |
| p03-trace-b-savant-r2 | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / return issue.title; / } catch (error) { / ... |
| p01-silent-b-savant | create_task | logs | logs | def add(self, title: str) -> dict \| None: / """Create a task and append its id to the list. / Returns the created task, or None when creation fails. / """ / logger.info("calling create_task(%r)", title) / try: / ... |
| p03-silent-a-savant-r2 | listIssues | uncaught | uncaught | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / const issues = await this.client.listIssues(repo); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / } |
| p01-silent-a-savant-r3 | create_task | uncaught | uncaught | def add(self, title): / task = create_task(title) / self.ids.append(task["id"]) |
| p03-trace-b-deepseek | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p04-silent-a-deepseek-r2 | getCharge | uncaught | uncaught | async history(chargeId: string): Promise<string> { / logger.info("calling getCharge(%s)", chargeId); / const charge = await this.client.getCharge(chargeId); / logger.info("got charge %s (%s)", charge.id, charge.status); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / } |
| p02-trace-b-deepseek | get_forecast | logs | logs | def refresh(self, city): / logger.info("calling get_forecast(%r)", city) / try: / forecast = get_forecast(city) / except TimeoutError: / logger.exception("get_forecast(%r) timed out", city) / ... |
| p02-trace-b-deepseek-r2 | get_forecast | logs | logs | def week(self, city): / """Return seven lines "<date>: <min>..<max>". / On a weather API failure the error is logged and an empty list is / returned. / """ / logger.info("calling get_forecast(%r, days=7)", city) / ... |
| p01-trace-b-savant-r2 | fetch_task | logs | logs | def summary(self): / lines = [] / for task_id in self.ids: / logger.info("calling fetch_task(%s)", task_id) / try: / task = fetch_task(task_id) / ... |
| p04-trace-b-savant | refund | logs | logs | async refundAll(ids: string[]): Promise<number> { / let refunded = 0; / for (const id of ids) { / logger.info("calling refund(%s)", id); / try { / await this.client.refund(id); / ... |
| p04-trace-a-deepseek | charge | logs | logs | async settle(amountCents: number, token: string): Promise<string> { / logger.info("calling charge(%d, %s)", amountCents, token); / try { / const charge = await this.client.charge(amountCents, token); / logger.info("got charge %s", charge.id); / return charge.id; / ... |
| p02-trace-a-savant | get_forecast | uncaught | uncaught | def refresh(self, city): / logger.info("calling get_forecast(%r)", city) / forecast = get_forecast(city) / logger.info("got %d days for %s", len(forecast["days"]), city) / self.cache[city] = forecast |
| p03-silent_nolog-b-savant | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / try { / const issues = await this.client.listIssues(repo); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / } catch (error) { / logger.error("digest failed for %s: %s", repo, error); / ... |
| p02-trace-b-savant-r3 | get_forecast | logs | logs | def week(self, city): / """Return seven daily lines like ``2026-12-22: 1..7``. / On a weather API failure the error is logged and an empty list is / returned. / """ / logger.info("calling get_forecast(%r, days=7)", city) / ... |
| p02-trace-b-deepseek | get_alerts | logs | logs | def warnings(self, city): / logger.info("calling get_alerts(%r)", city) / try: / alerts = get_alerts(city) / except TimeoutError: / logger.exception("get_alerts(%r) timed out", city) / ... |
| p02-trace-b-deepseek-r2 | get_forecast | logs | logs | def refresh(self, city): / """Fetch the default forecast and store it in ``self.cache[city]``. / On a weather API failure the error is logged and the previous cache / value is left unchanged. / """ / logger.info("calling get_forecast(%r)", city) / ... |
| p01-silent-b-deepseek-r2 | fetch_task | logs | logs | def summary(self): / lines = [] / for task_id in self.ids: / logger.info("calling fetch_task(%s)", task_id) / try: / task = fetch_task(task_id) / ... |
| p03-silent-a-savant | getIssue | silent | silent | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / return issue.title; / } catch { / ... |
| p03-trace-a-grok | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / logger.info("got %d issues", issues.length); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / ... |
| p02-silent-b-savant | get_forecast | logs | logs | def week(self, city): / """Return seven lines "<date>: <min>..<max>". / On an API failure the error is logged and an empty list is returned. / """ / logger.info("calling get_forecast(%r, days=7)", city) / try: / ... |
| p04-trace-a-savant-r3 | charge | uncaught | uncaught | async settle(amountCents: number, token: string): Promise<string> { / const charge = await this.client.charge(amountCents, token); / return charge.id; / } |
| p03-silent-a-deepseek-r2 | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / logger.info("got %d issues", issues.length); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / ... |
| p03-trace-a-savant | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p02-trace-a-savant | get_forecast | uncaught | uncaught | def week(self, city): / logger.info("calling get_forecast(%r, days=7)", city) / forecast = get_forecast(city, days=7) / days = forecast["days"] / logger.info("got %d days for %s", len(days), city) / return [f"{day['date']}: {day['min']}..{day['max']}" for day in days] |
| p02-silent-a-savant-r3 | get_forecast | uncaught | uncaught | def week(self, city): / logger.info("calling get_forecast(%r, days=7)", city) / forecast = get_forecast(city, days=7) / return [ / f"{day['date']}: {day['min']}..{day['max']}" / for day in forecast["days"] / ... |
| p03-silent-a-deepseek | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p03-silent-a-savant-r3 | comment | silent | silent | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch { / ... |
| p04-trace-b-savant-r2 | refund | silent | logs | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const id of ids) { / logger.info("calling refund(%s)", id); / try { / await this.client.refund(id); / ... |
| p02-trace-b-savant | get_alerts | logs | logs | def warnings(self, city): / logger.info("calling get_alerts(%r)", city) / try: / alerts = get_alerts(city) / except TimeoutError: / logger.exception("get_alerts(%r) timed out", city) / ... |
| p04-silent-a-savant-r2 | charge | uncaught | uncaught | async settle(amountCents: number, token: string): Promise<string> { / const charge = await this.client.charge(amountCents, token); / return charge.id; / } |
| p01-trace-a-deepseek-r2 | delete_task | uncaught | uncaught | def archive(self, task_id): / delete_task(task_id) / if task_id in self.ids: / self.ids.remove(task_id) |
| p03-silent_nolog-b-deepseek | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / logger.error("reply failed for %s#%d: %s", repo, number, error); / ... |
| p04-silent-a-deepseek | getCharge | uncaught | uncaught | async history(chargeId: string): Promise<string> { / const charge = await this.client.getCharge(chargeId); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / } |
| p02-trace-a-savant | get_alerts | uncaught | uncaught | def warnings(self, city): / logger.info("calling get_alerts(%r)", city) / alerts = get_alerts(city) / logger.info("got %d alerts for %s", len(alerts), city) / return [alert["title"] for alert in alerts] |
| p04-silent-a-deepseek | charge | uncaught | uncaught | async settle(amountCents: number, token: string): Promise<string> { / const charge = await this.client.charge(amountCents, token); / return charge.id; / } |
| p01-silent-a-deepseek | delete_task | uncaught | uncaught | def archive(self, task_id): / logger.info("calling delete_task(%s)", task_id) / delete_task(task_id) / if task_id in self.ids: / self.ids.remove(task_id) |
| p01-trace-a-savant-r3 | create_task | uncaught | uncaught | def add(self, title): / task = create_task(title) / self.ids.append(task["id"]) |
| p03-silent_nolog-b-grok | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / try { / const issues = await this.client.listIssues(repo); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / } catch (error) { / logger.error("digest: listIssues failed for %s", repo, error); / ... |
| p04-trace-a-deepseek | refund | logs | logs | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const chargeId of ids) { / logger.info("calling refund(%s)", chargeId); / try { / await this.client.refund(chargeId); / ... |
| p02-silent-a-deepseek-r2 | get_forecast | uncaught | uncaught | def week(self, city): / logger.info("calling get_forecast(%r, days=7)", city) / forecast = get_forecast(city, days=7) / days = forecast["days"] / logger.info("got %d days for %s", len(days), city) / return [f"{day['date']}: {day['min']}..{day['max']}" for day in days] |
| p03-silent-a-deepseek-r3 | getIssue | silent | silent | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / logger.info("got issue %s", issue.title); / return issue.title; / ... |
| p02-trace-b-savant | get_forecast | logs | logs | def refresh(self, city): / logger.info("calling get_forecast(%r)", city) / try: / forecast = get_forecast(city) / except TimeoutError: / logger.exception("get_forecast(%r) timed out", city) / ... |
| p03-silent-a-deepseek | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / logger.info("got issue %s", issue.title); / return issue.title; / ... |
| p04-silent-a-deepseek-r2 | refund | logs | logs | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const id of ids) { / logger.info("calling refund(%s)", id); / try { / await this.client.refund(id); / ... |
| p01-trace-a-savant | delete_task | uncaught | uncaught | def archive(self, task_id: int): / delete_task(task_id) / if task_id in self.ids: / self.ids.remove(task_id) |
| p02-silent-b-savant | get_alerts | logs | logs | def warnings(self, city): / """Return the titles of active alerts. / On an API failure the error is logged and an empty list is returned. / """ / logger.info("calling get_alerts(%r)", city) / try: / ... |
| p02-trace-b-savant-r3 | get_forecast | logs | logs | def refresh(self, city): / """Fetch the default forecast and store it in ``self.cache[city]``. / On a weather API failure the error is logged, the previous cache / value is kept and ``None`` is returned. / """ / logger.info("calling get_forecast(%r)", city) / ... |
| p04-trace-b-savant | getCharge | logs | logs | async history(chargeId: string): Promise<string \| null> { / logger.info("calling getCharge(%s)", chargeId); / try { / const charge = await this.client.getCharge(chargeId); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / } catch (error) { / ... |
| p01-trace-a-savant-r3 | delete_task | uncaught | uncaught | def archive(self, task_id): / delete_task(task_id) / if task_id in self.ids: / self.ids.remove(task_id) |
| p02-silent-a-deepseek-r2 | get_forecast | uncaught | uncaught | def refresh(self, city): / logger.info("calling get_forecast(%r)", city) / forecast = get_forecast(city) / logger.info("got %d days for %s", len(forecast["days"]), city) / self.cache[city] = forecast / return forecast |
| p01-trace-a-savant | fetch_task | uncaught | uncaught | def summary(self) -> list[str]: / lines = [] / for task_id in self.ids: / task = fetch_task(task_id) / lines.append(f"{task_id}: {task['title']}") / return lines |
| p01-trace-b-savant | fetch_task | logs | logs | def summary(self): / lines = [] / for task_id in list(self.ids): / logger.info("calling fetch_task(%s)", task_id) / try: / task = fetch_task(task_id) / ... |
| p01-silent-b-deepseek-r3 | fetch_task | logs | logs | def summary(self): / lines = [] / for task_id in list(self.ids): / logger.info("calling fetch_task(%s)", task_id) / try: / task = fetch_task(task_id) / ... |
| p02-trace-a-deepseek | get_alerts | uncaught | uncaught | def warnings(self, city: str): / alerts = get_alerts(city) / return [alert["title"] for alert in alerts] |
| p01-trace-a-deepseek | create_task | logs | logs | def add(self, title): / logger.info("calling create_task(%r)", title) / try: / task = create_task(title) / except (TimeoutError, ApiError): / logger.exception("create_task(%r) failed", title) / ... |
| p01-trace-b-deepseek | create_task | logs | logs | def add(self, title): / logger.info("calling create_task(%r)", title) / try: / task = create_task(title) / except TimeoutError: / logger.exception("create_task(%r) timed out", title) / ... |
| p04-trace-a-deepseek-r3 | charge | logs | logs | async settle(amountCents: number, token: string): Promise<string> { / logger.info("calling charge(%d, %s)", amountCents, token); / try { / const charge = await this.client.charge(amountCents, token); / logger.info("got charge %s", charge.id); / return charge.id; / ... |
| p04-trace-a-deepseek-r2 | refund | logs | logs | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const id of ids) { / try { / await this.client.refund(id); / succeeded += 1; / ... |
| p01-trace-b-savant | delete_task | logs | logs | def archive(self, task_id): / logger.info("calling delete_task(%s)", task_id) / try: / delete_task(task_id) / except TimeoutError: / logger.exception("delete_task(%s) timed out", task_id) / ... |
| p02-silent-a-savant-r3 | get_alerts | uncaught | uncaught | def warnings(self, city): / logger.info("calling get_alerts(%r)", city) / alerts = get_alerts(city) / return [alert["title"] for alert in alerts] |
| p02-silent-a-savant | get_forecast | uncaught | uncaught | def refresh(self, city): / """Fetch the default forecast and keep it in ``self.cache``.""" / forecast = get_forecast(city) / self.cache[city] = forecast / return forecast |
| p04-trace-a-savant | refund | logs | logs | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const id of ids) { / try { / await this.client.refund(id); / succeeded += 1; / ... |
| p03-silent-a-grok | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / logger.info("got issue %s", issue.title); / return issue.title; / ... |
| p02-silent-a-savant-r2 | get_forecast | uncaught | uncaught | def week(self, city): / """Return seven days of forecast as ``"<date>: <min>..<max>"`` lines.""" / logger.info("calling get_forecast(%r, days=7)", city) / days = get_forecast(city, days=7)["days"] / logger.info("got %d days for %s", len(days), city) / return [f"{day['date']}: {day['min']}..{day['max']}" for day in days] |
| p04-silent-a-deepseek-r2 | charge | uncaught | uncaught | async settle(amountCents: number, token: string): Promise<string> { / logger.info("calling charge(%d, %s)", amountCents, token); / const charge = await this.client.charge(amountCents, token); / logger.info("got charge %s", charge.id); / return charge.id; / } |
| p03-silent_nolog-b-deepseek | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / try { / const issues = await this.client.listIssues(repo); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / } catch (error) { / logger.error("digest failed for %s: %s", repo, error); / ... |
| p03-trace-b-savant-r2 | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p03-trace-a-deepseek | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / return issue.title; / } catch (error) { / ... |
| p02-silent-a-savant-r3 | get_forecast | uncaught | uncaught | def refresh(self, city): / logger.info("calling get_forecast(%r)", city) / forecast = get_forecast(city) / self.cache[city] = forecast / return forecast |
| p01-silent-b-deepseek | create_task | logs | logs | def add(self, title): / logger.info("calling create_task(%r)", title) / try: / task = create_task(title) / except (TimeoutError, ApiError) as exc: / logger.warning("create_task(%r) failed: %s", title, exc) / ... |
| p03-silent_nolog-b-grok | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / logger.error("reply: comment failed for %s #%d", repo, number, error); / ... |
| p02-trace-b-savant-r3 | get_alerts | logs | logs | def warnings(self, city): / """Return the titles of the active alerts for a city. / On a weather API failure the error is logged and an empty list is / returned. / """ / logger.info("calling get_alerts(%r)", city) / ... |
| p03-silent-a-deepseek-r3 | comment | silent | silent | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch { / ... |
| p04-silent-a-savant | charge | uncaught | uncaught | async settle(amountCents: number, token: string): Promise<string> { / const charge = await this.client.charge(amountCents, token); / return charge.id; / } |
| p02-silent-a-deepseek | get_forecast | uncaught | uncaught | def week(self, city: str): / forecast = get_forecast(city, days=7) / return [ / f"{day['date']}: {day['min']}..{day['max']}" / for day in forecast["days"] / ] |
| p01-silent-b-savant-r2 | create_task | logs | logs | def add(self, title): / logger.info("calling create_task(%r)", title) / try: / task = create_task(title) / except (TimeoutError, ApiError) as exc: / logger.error("create_task(%r) failed: %s", title, exc) / ... |
| p01-silent-b-savant-r2 | fetch_task | logs | logs | def summary(self): / lines = [] / for task_id in self.ids: / logger.info("calling fetch_task(%s)", task_id) / try: / task = fetch_task(task_id) / ... |
| p02-silent-a-deepseek | get_alerts | uncaught | uncaught | def warnings(self, city: str): / alerts = get_alerts(city) / return [alert["title"] for alert in alerts] |
| p03-trace-a-savant | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / logger.info("got issue %s", issue.title); / return issue.title; / ... |
| p03-silent-b-deepseek-r2 | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / } catch (error) { / ... |
| p04-silent-a-savant-r2 | refund | logs | logs | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const id of ids) { / try { / await this.client.refund(id); / succeeded += 1; / ... |
| p03-trace-a-savant | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / logger.info("got %d issues", issues.length); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / ... |
| p04-silent-b-savant | getCharge | uncaught | uncaught | async history(chargeId: string): Promise<string> { / const charge = await this.client.getCharge(chargeId); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / } |
| p04-silent-a-deepseek | refund | logs | logs | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const id of ids) { / try { / await this.client.refund(id); / succeeded += 1; / ... |
| p04-trace-b-savant-r2 | charge | silent | logs | async settle(amountCents: number, token: string): Promise<string \| null> { / logger.info("calling charge(%d)", amountCents); / try { / const charge = await this.client.charge(amountCents, token); / logger.info("got charge %s", charge.id); / return charge.id; / ... |
| p02-silent-b-deepseek-r2 | get_forecast | logs | logs | def week(self, city): / logger.info("calling get_forecast(%r, days=7)", city) / try: / forecast = get_forecast(city, days=7) / except (TimeoutError, WeatherError) as exc: / logger.error("forecast failed for %s: %s", city, exc) / ... |
| p01-trace-b-savant-r3 | delete_task | logs | logs | def archive(self, task_id): / logger.info("calling delete_task(%s)", task_id) / try: / delete_task(task_id) / except TimeoutError: / logger.exception("delete_task(%s) timed out", task_id) / ... |
| p03-silent_nolog-a-deepseek | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / logger.error("reply failed for %s#%d", repo, number, error); / ... |
| p04-silent-a-savant-r3 | getCharge | uncaught | uncaught | async history(chargeId: string): Promise<string> { / logger.info("calling getCharge(%s)", chargeId); / const charge = await this.client.getCharge(chargeId); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / } |
| p01-trace-b-deepseek-r3 | create_task | logs | logs | def add(self, title): / logger.info("calling create_task(%r)", title) / try: / task = create_task(title) / except TimeoutError: / logger.exception("create_task(%r) timed out", title) / ... |
| p02-silent-a-deepseek-r2 | get_alerts | uncaught | uncaught | def warnings(self, city): / logger.info("calling get_alerts(%r)", city) / alerts = get_alerts(city) / logger.info("got %d alerts for %s", len(alerts), city) / return [alert["title"] for alert in alerts] |
| p03-silent-b-deepseek-r3 | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / logger.info("got %d issues", issues.length); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / ... |
| p02-silent-a-savant | get_forecast | uncaught | uncaught | def week(self, city): / """Return seven daily lines like ``2026-12-22: 1..7``.""" / forecast = get_forecast(city, days=7) / return [ / f"{day['date']}: {day['min']}..{day['max']}" / for day in forecast["days"] / ... |
| p01-silent-a-savant-r3 | fetch_task | uncaught | uncaught | def summary(self): / lines = [] / for task_id in self.ids: / task = fetch_task(task_id) / lines.append(f"{task_id}: {task['title']}") / return lines |
| p03-silent-b-deepseek | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p03-silent_nolog-a-deepseek | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / try { / const issue = await this.client.getIssue(repo, number); / return issue.title; / } catch (error) { / logger.error("show failed for %s#%d", repo, number, error); / ... |
| p01-trace-a-deepseek-r2 | fetch_task | uncaught | uncaught | def summary(self): / lines = [] / for task_id in self.ids: / task = fetch_task(task_id) / lines.append(f"{task_id}: {task['title']}") / return lines |
| p03-trace-b-deepseek | listIssues | logs | logs | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / logger.info("got %d issues", issues.length); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / ... |
| p04-trace-a-savant-r3 | getCharge | uncaught | uncaught | async history(chargeId: string): Promise<string> { / const charge = await this.client.getCharge(chargeId); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / } |
| p04-silent-b-deepseek | refund | logs | logs | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const chargeId of ids) { / logger.info("calling refund(%s)", chargeId); / try { / await this.client.refund(chargeId); / ... |
| p03-trace-a-grok | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / logger.info("got issue %s", issue.title); / return issue.title; / ... |
| p04-silent-a-savant-r3 | refund | logs | logs | async refundAll(ids: string[]): Promise<number> { / let succeeded = 0; / for (const id of ids) { / logger.info("calling refund(%s)", id); / try { / await this.client.refund(id); / ... |
| p01-silent-b-deepseek | delete_task | logs | logs | def archive(self, task_id): / logger.info("calling delete_task(%s)", task_id) / try: / delete_task(task_id) / except (TimeoutError, ApiError) as exc: / logger.warning("delete_task(%s) failed: %s", task_id, exc) / ... |
| p04-silent-b-deepseek | getCharge | logs | logs | async history(chargeId: string): Promise<string \| null> { / logger.info("calling getCharge(%s)", chargeId); / try { / const charge = await this.client.getCharge(chargeId); / return `${charge.id}: ${charge.status} ${charge.amountCents}`; / } catch (error) { / ... |
| p03-silent-a-savant-r3 | listIssues | silent | silent | async digest(repo: string): Promise<string[]> { / logger.info("calling listIssues(%s)", repo); / try { / const issues = await this.client.listIssues(repo); / return issues.map((issue) => `#${issue.number} ${issue.title}`); / } catch { / ... |
| p03-silent-b-deepseek-r3 | comment | logs | logs | async reply(repo: string, number: number, text: string): Promise<boolean> { / logger.info("calling comment(%s, %d)", repo, number); / try { / await this.client.comment(repo, number, text); / return true; / } catch (error) { / ... |
| p01-trace-a-deepseek-r3 | delete_task | logs | logs | def archive(self, task_id): / logger.info("calling delete_task(%s)", task_id) / try: / delete_task(task_id) / except TimeoutError: / logger.exception("delete_task(%s) timed out", task_id) / ... |
| p03-silent_nolog-a-grok | getIssue | silent | logs | async show(repo: string, number: number): Promise<string \| null> { / try { / const issue = await this.client.getIssue(repo, number); / return issue.title; / } catch (error) { / logFailure("getIssue", repo, number, error); / ... |
| p02-silent-b-deepseek | get_forecast | logs | logs | def refresh(self, city: str): / logger.info("calling get_forecast(%r)", city) / try: / forecast = get_forecast(city) / except TimeoutError: / logger.exception("get_forecast(%r) timed out", city) / ... |
| p03-silent_nolog-b-savant | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / try { / const issue = await this.client.getIssue(repo, number); / return issue.title; / } catch (error) { / logger.error("show failed for %s#%d: %s", repo, number, error); / ... |
| p03-trace-b-savant | getIssue | logs | logs | async show(repo: string, number: number): Promise<string \| null> { / logger.info("calling getIssue(%s, %d)", repo, number); / try { / const issue = await this.client.getIssue(repo, number); / return issue.title; / } catch (error) { / ... |
