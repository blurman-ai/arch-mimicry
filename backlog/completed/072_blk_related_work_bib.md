# [PAPER][LIT] Обзор литературы и проверенный references.bib (20–30 ссылок)

**Status:** completed
**Module:** PAPER / `paper/references.bib`, `paper/draft.tex` (только §2 Background and related work)
**Priority:** blocker
**Difficulty:** M
**Blocks:** #071
**Blocked by:** —
**Related:** #014, #065

## Зачем (пункт 2 аудита ACM SIGSOFT)

В текущем `paper/references.bib` всего **4 ссылки** (`fowler`, `pearce`, `min`, `li`), а в §2 висит `\todo{}` на строке 70. Для ECOOP 2027 это формальный блокер к подаче: нужен проверенный обзор по пяти направлениям без единой выдуманной ссылки.

_Не зависит от `Singapore` и от `#070` — можно запускать прямо сейчас параллельно._

## Scope

1. Подобрать и **проверить по первоисточнику** (точное название, авторы, площадка, год, DOI/URL) **20–30 работ** по темам:
   - каталоги и детекторы code smells (Fowler, Fontana/Palomba/Bavota, Arcan/Designite);
   - генеалогия клонов и распространение копипасты / локальных конвенций (Kim, Allamanis, coding conventions);
   - качество и безопасность кода, генерируемого LLM (Pearce, Perry, Yetistiren и свежие 2024–2026 работы);
   - in-context imitation и repo-level контекст кодовых агентов (Min et al., SWE-bench, repository-level code generation);
   - исследования AI-агентов в публичных GitHub-репозиториях / MSR (Li, Zhang & Hassan и свежие датасеты).
2. Добавить записи в `paper/references.bib` (ветка `paper/ecoop-draft`).
3. Расширить §2 в `paper/draft.tex` и убрать `\todo{}` на строке 70 (текст в других секциях не трогать, чтобы не конфликтовать с `#070`/`#068`).

## Acceptance

1. В `paper/references.bib` ≥ 20 проверенных записей (каждая проверена через web search / Crossref / arXiv, ноль выдуманных).
2. `pdflatex + bibtex` собирается без `Undefined citation`.
3. `\todo{}` в §2 закрыт.
