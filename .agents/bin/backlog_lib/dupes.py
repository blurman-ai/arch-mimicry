#!/usr/bin/env python3
# ведомый файл baseline: template/bin/backlog_lib/dupes.py; правка — в dgtls/baseline, здесь затирается накатом
"""Поиск дублей в бэклоге: две задачи об одном и том же.

Дубли заводятся не по недосмотру, а механикой. Как только в трекер пишет больше
одного источника — мост из таблицы, бот из чата, люди руками — ни один из них не
видит остальных, и один и тот же отказ приходит двумя путями сразу. Замер,
ради которого прибор заведён, — в `docs/sources.md`.

Отсюда третий сторож — здесь. Он ничего не закрывает: находит пары и называет
причину, а решение «дубль или нет» остаётся за человеком или агентом. Проверка
идёт по зеркалу задач на диске и в сеть не ходит.

Признаки, все слабые поодиночке:

1. **Общий номер внешней записи.** Строку таблицы или карточку называют «ID 9»,
   и это написание уезжает и в задачу робота, и в пересказ человека. Совпадение
   номера — почти приговор, но только почти.
2. **Одинаковый заголовок.** Ловит короткие постановки, где сравнивать тексты
   не на чем.
3. **Сходство текста.** Вес слова — обратная частота по всему бэклогу: слова,
   которые в каждой второй задаче проекта, веса почти не имеют. Считается доля
   общего веса от меньшей из двух задач, а не от объединения: постановка на
   экран текста длиннее строки таблицы вдесятеро, и Жаккар на такой паре молчит.

Кто пишет в трекер **этого** проекта — не знание прибора, а факт проекта:
подписи роботов и формат номера записи задаются блоком `task_sources` в
`.agents/repos.yaml`. Без него остаётся один признак из трёх — сходство текста,
— и отчёт говорит об этом вслух, а не молчит.
"""

from __future__ import annotations

import math
import re

#: Ниже этой доли общего веса пара не показывается. Порог выставлен по живому
#: бэклогу 18.08.2026 (307 задач): при 0.5 остаётся 13 пар, при 0.4 — 39, и
#: список перестают читать.
THRESHOLD = 0.5

#: Задача легче этого веса в сравнение текстов не идёт: «Аналитика (refresh)» —
#: три значимых слова, и любое совпадение двух из них даёт единицу. Такие
#: короткие постановки ловятся другим признаком — совпадением заголовка.
#: Единица веса — одно слово, которое во всём бэклоге встретилось однажды;
#: замер 18.08.2026: пол 3 оставляет 31 пару, пол 4 — 13, пол 6 — 8.
MIN_MASS = 4.0

#: Меньше стольких общих слов — совпадение случайное, каким бы ни был вес.
MIN_SHARED = 3

#: Сколько пар печатать. Обрезка названа вслух: молчаливый потолок читается как
#: «дублей больше нет» (правило «no silent caps»).
TOP = 20

#: Слово короче этого в счёт не идёт: предлоги, союзы и обрывки.
MIN_WORD = 4

#: Хвост длиннее этого у слова отбрасывается — грубая замена лемматизации.
#: «оплата», «оплаты», «оплате» → «оплат»; словарь морфологии ради поиска
#: дублей тянуть не за что.
STEM = 5

_WORD_RE = re.compile(r"[а-яёa-z0-9]+")

#: Как называют номер внешней записи, если проект не сказал иначе: «ID 9»,
#: «ID9», «id №9».
DEFAULT_RECORD_ID = r"\bid\s*№?\s*(\d{1,3})\b"


def _compile(pattern: str):
    return re.compile(pattern, re.IGNORECASE | re.S)


class Sources:
    """Кто пишет в трекер этого проекта и чем подписывается.

    Строится из блока `task_sources` манифеста. Пустой блок — рабочее
    состояние, а не ошибка: в проекте, куда пишут только руками, ни подписей,
    ни номеров записей нет, и остаётся сходство текста. Отличать «не настроено»
    от «настроено и пусто» незачем — на поведение это не влияет; влияет то,
    что отчёт называет, скольких признаков у него нет.
    """

    def __init__(self, spec: dict | None = None):
        spec = spec or {}
        self.record_id = _compile(spec.get("record_id") or DEFAULT_RECORD_ID)
        self.origins = []
        self.boilerplate = []
        self.row_ids = []
        for entry in spec.get("sources") or []:
            name = entry.get("name") or "источник"
            if entry.get("marker"):
                self.origins.append((name, _compile(entry["marker"])))
            for pattern in entry.get("boilerplate") or []:
                self.boilerplate.append(_compile(pattern))
            if entry.get("row_id"):
                self.row_ids.append(_compile(entry["row_id"]))

    @property
    def configured(self) -> bool:
        """Названы ли роботы. Нет — работает один признак из трёх."""
        return bool(self.origins)

    def origin(self, text: str) -> str:
        """Каким путём задача попала в трекер; неопознанное — «руками»."""
        for name, pattern in self.origins:
            if pattern.search(text):
                return name
        return "руками"

    def strip_boilerplate(self, text: str) -> str:
        """Убрать одинаковые для источника хвосты.

        Подпись робота одна на всех его задачах: без обрезки любые две задачи
        одного источника похожи на 0.9 просто потому, что подписаны одинаково
        (замер 18.08.2026: шесть задач моста дали пятнадцать «пар» из воздуха).
        """
        for pattern in self.boilerplate:
            text = pattern.sub("", text)
        return text

    def record_ids(self, text: str) -> set[str]:
        """Номера внешних записей, названные в тексте: «ID 9» → {«9»}."""
        return {m.group(1) for m in self.record_id.finditer(text)}

    def rows(self, text: str) -> set[str]:
        """Номера строк из хвостов, которые дописывают роботы."""
        out: set[str] = set()
        for pattern in self.row_ids:
            out |= {m.group(1) for m in pattern.finditer(text)}
        return out


#: Проект ничего не сказал: сходство текста работает, признаки записи — нет.
NO_SOURCES = Sources()


def words(text: str) -> set[str]:
    """Значимые слова текста, огрублённые до основы."""
    out = set()
    for raw in _WORD_RE.findall(text.lower().replace("ё", "е")):
        if len(raw) < MIN_WORD or raw.isdigit():
            continue
        out.add(raw[:STEM])
    return out


class Doc:
    """Задача, приведённая к тому, по чему ищутся дубли."""

    def __init__(self, name, title, text, is_open, link="", settled=False,
                 sources: Sources | None = None):
        src = sources or NO_SOURCES
        self.name = name
        self.title = title
        self.text = text
        self.is_open = is_open
        self.link = link
        # Закрыта причиной `duplicate`: про её пару уже решили, показывать нечего.
        self.settled = settled
        whole = f"{title}\n{text}"
        self.words = words(f"{title}\n{src.strip_boilerplate(text)}")
        self.ids = src.record_ids(whole)
        self.rows = src.rows(whole)
        self.origin = src.origin(whole)
        # Заголовок без префикса «app#473 — »: две одинаково названные задачи
        # ловятся даже тогда, когда сравнивать тексты не на чем.
        self.short_title = " ".join(
            words(title.split("—", 1)[-1])
        ) or ""


class Pair:
    """Пара похожих задач и то, чем именно они похожи."""

    def __init__(self, left, right, score, reasons):
        self.left = left
        self.right = right
        self.score = score
        self.reasons = reasons

    @property
    def key(self):
        return tuple(sorted((self.left.name, self.right.name)))

    @property
    def exact(self) -> int:
        """Сколько точных признаков у пары — сходство текста к ним не относится."""
        return sum(1 for r in self.reasons if not r.startswith("сходство"))


def idf(docs: list[Doc]) -> dict[str, float]:
    """Вес слова — обратная частота по бэклогу, приведённая к единице.

    Без веса частые слова предметной области роднят любые две задачи проекта:
    в бэклоге они почти в каждой. Вес считается по тому же корпусу, в котором
    ищем, — отдельного словаря заводить не на чем.

    Делением на `log(всего)` вес встреченного однажды слова равен единице при
    любом размере корпуса. Без приведения порог `MIN_MASS` означал бы разное
    на бэклоге из трёхсот задач и на подставном из восьми — и контрольный
    случай пришлось бы подгонять под живой корпус, а не наоборот.
    """
    total = len(docs) or 1
    scale = math.log(total) if total > 1 else 1.0
    seen: dict[str, int] = {}
    for doc in docs:
        for word in doc.words:
            seen[word] = seen.get(word, 0) + 1
    return {word: math.log(total / count) / scale for word, count in seen.items()}


def similarity(left: Doc, right: Doc, weights: dict[str, float]) -> float:
    """Доля общего веса от меньшей из двух задач.

    Именно от меньшей, а не от объединения: строка таблицы — одна фраза,
    постановка бота — экран текста, и при делении на объединение настоящая
    пара даёт 0.15. Цена решения — длинная задача легко «содержит» короткую,
    поэтому порог высокий, а показ — не приговор.
    """
    shared = left.words & right.words
    if not shared:
        return 0.0
    weight = lambda ws: sum(weights.get(w, 0.0) for w in ws)  # noqa: E731
    smaller = min(weight(left.words), weight(right.words))
    if smaller <= 0:
        return 0.0
    return weight(shared) / smaller


def comparable(left: Doc, right: Doc, weights: dict[str, float]) -> bool:
    """Есть ли в паре что сравнивать: хватает ли веса и общих слов.

    Короткая постановка в три слова даёт единицу сходства на совпадении двух из
    них. Замер 18.08.2026: без этого порога 116 пар из 307 задач, почти все —
    пары коротких заголовков.
    """
    if len(left.words & right.words) < MIN_SHARED:
        return False
    weight = lambda ws: sum(weights.get(w, 0.0) for w in ws)  # noqa: E731
    return min(weight(left.words), weight(right.words)) >= MIN_MASS


def find_dupes(docs: list[Doc], threshold: float = THRESHOLD) -> list[Pair]:
    """Пары-кандидаты, от самой похожей к самой дальней.

    Берутся только пары, где хоть одна задача открыта: две закрытые задачи об
    одном уже никому не мешают, а вот открытая копия закрытой — мешает, её и
    надо увидеть.

    Пара, где одну сторону уже закрыли причиной `duplicate`, не показывается:
    решение по ней принято, и повторное «похоже на дубли» — приглашение
    принять его второй раз. Пара, закрытая любой другой причиной, остаётся:
    «сделали и завели снова» — как раз то, что надо заметить.
    """
    weights = idf(docs)
    pairs: list[Pair] = []
    for i, left in enumerate(docs):
        for right in docs[i + 1:]:
            if not (left.is_open or right.is_open):
                continue
            if left.settled or right.settled:
                continue
            reasons = []
            common_ids = left.ids & right.ids
            if common_ids:
                reasons.append(
                    "общий номер записи: ID " + ", ".join(sorted(common_ids))
                )
            same_robot = left.origin == right.origin != "руками"
            if same_robot and (left.rows & right.rows):
                reasons.append("робот перенёс запись дважды")
            if left.short_title and left.short_title == right.short_title:
                reasons.append("одинаковый заголовок")
            score = 0.0
            if comparable(left, right, weights):
                score = similarity(left, right, weights)
                if score >= threshold:
                    reasons.append(f"сходство текста {score:.2f}")
            if not reasons:
                continue
            pairs.append(Pair(left, right, score, reasons))
    # Сначала точные признаки — общий номер записи и одинаковый заголовок:
    # они говорят «одна и та же запись», а сходство текста только «похоже».
    pairs.sort(key=lambda p: (-p.exact, -p.score))
    return pairs


def render(pairs: list[Pair], total: int, top: int = TOP,
           sources: Sources | None = None) -> str:
    """Отчёт для человека: пара, чем похожи, что с ней делать."""
    unconfigured = sources is not None and not sources.configured
    # Молчаливо ослабевший поиск читается как «дублей нет»: сказать вслух, что
    # работал один признак из трёх, дешевле, чем потом искать, почему прибор
    # ничего не находит в проекте, где дубли есть.
    note = [
        "Роботы, пишущие в трекер, в манифесте не названы (`task_sources` в",
        ".agents/repos.yaml): работало сходство текста, а общий номер записи и",
        "подписи источников — нет.",
    ] if unconfigured else []

    if not pairs:
        head = (f"дублей не нашлось: {total} задач, ни одной пары выше порога "
                f"{THRESHOLD:.2f}")
        return "\n".join([head, *(["", *note] if note else [])]) + "\n"

    lines = [f"похожих пар: {len(pairs)} (из {total} задач)", ""]
    for pair in pairs[:top]:
        left, right = pair.left, pair.right
        lines.append(f"  {left.name} ({left.origin}) ↔ {right.name} ({right.origin})")
        lines.append(f"    {'; '.join(pair.reasons)}")
        lines.append(f"    {left.title[:78]}")
        lines.append(f"    {right.title[:78]}")
        lines.append("")
    if len(pairs) > top:
        lines.append(
            f"…и ещё {len(pairs) - top} пар ниже по списку — показаны первые {top}."
        )
        lines.append("")
    if note:
        lines += note + [""]
    lines += [
        "Решает агент или человек, а не скрипт: настоящий дубль — закрыть",
        "причиной `duplicate` с одной строкой про оставшуюся задачу, разные",
        "задачи — оставить и, если связаны, сказать это комментарием.",
        "Причина ставится через API: gh api -X PATCH repos/OWNER/REPO/issues/N",
        "-f state=closed -f state_reason=duplicate — `gh issue close` такого",
        "значения не знает и поставит `not planned`, то есть «отменена».",
    ]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Контрольный случай
# ---------------------------------------------------------------------------

#: Подставный проект: мост из таблицы и бот из чата. Тем же блоком описывается
#: живой проект в `.agents/repos.yaml` — контрольный случай проверяет и разбор
#: настройки, а не только счёт.
_SPEC = {
    "record_id": r"\bid\s*№?\s*(\d{1,3})\b",
    "sources": [
        {"name": "таблица",
         "marker": r"Перенесено роботом из \[таблиц",
         "boilerplate": [r"Перенесено роботом из \[таблиц.*"],
         "row_id": r"строка (\d{1,4})"},
        {"name": "чат",
         "marker": r"Заведено ботом из чата",
         "boilerplate": [r"_Заведено ботом из чата.*"]},
    ],
}

#: Хвост моста — одинаковый у всех задач из таблицы. На нём проверка обязана
#: молчать: подпись робота не делает две записи одной.
_BRIDGE_TAIL = (
    "\n\nПеренесено роботом из [таблицы обратной связи](https://example.test), "
    "строка {row} (ID {id}). Разбор: настоящая задача — снять метку `triage`, "
    "дубль или не баг — закрыть с одной строкой почему."
)

_CHAT_TAIL = "\n\n---\n_Заведено ботом из чата по сообщению от @кто-то._"


def _docs(sources: Sources) -> list[Doc]:
    return [
        # Строка таблицы и её же пересказ в чате: общий номер записи.
        Doc("aa-0828",
            "долго и не с первого раза переводит на оплату",
            "**Описание проблемы:** долго и не с первого раза переводит на "
            "https://payments.example.test/ для оплаты."
            + _BRIDGE_TAIL.format(row=10, id=9),
            True, sources=sources),
        Doc("bb-0294",
            "Fix slow redirect to payment page and extra window",
            "При покупке подписки долгий редирект на платёжную страницу и "
            "лишнее окно. Задача ID9 из чата." + _CHAT_TAIL,
            True, sources=sources),
        # Две одинаково названные задачи: сравнивать тексты не на чем.
        Doc("aa-0473", "aa#473 — Аналитика (refresh)", "Текста нет.", True,
            sources=sources),
        Doc("aa-0474", "aa#474 — Аналитика (refresh)", "Текста нет.", True,
            sources=sources),
        # Пара, которая ловится только текстом: слова редкие, обе длинные.
        Doc("aa-0756",
            "Письмо-подтверждение одно на сотрудника: убрать повторную отправку",
            "Сотруднику при добавлении уходит два письма подтверждения адреса: "
            "одно из приглашения, второе из подтверждения адреса. Убрать "
            "повторную отправку письма подтверждения на тот же адрес.",
            True, sources=sources),
        Doc("aa-0761",
            "Одно письмо на адрес: убрать вторые отправки неподтверждённому",
            "Убрать повторную отправку письма подтверждения адреса сотруднику: "
            "при добавлении сотрудника уходит два письма на один адрес.",
            True, sources=sources),
        # Контрольный случай: разные задачи одного робота. Общего — только
        # подпись моста, и её недостаточно.
        Doc("aa-0824", "не открывается страница генерации",
            "**Описание проблемы:** не генерится курс в бесплатном формате."
            + _BRIDGE_TAIL.format(row=8, id=7), True, sources=sources),
        # Контрольный случай: короткая постановка на общую тему проекта.
        Doc("aa-0131", "Перегенерация курса", "Текста нет.", True,
            sources=sources),
        # Контрольный случай: пара, по которой уже решили. Текст тот же, что у
        # aa-0756/aa-0761, то есть сходство заведомо выше порога, — и всё равно
        # показываться она не должна: closed as duplicate.
        Doc("aa-0744",
            "Письмо подтверждения сотруднику не отправляется",
            "Убрать повторную отправку письма подтверждения адреса сотруднику: "
            "при добавлении сотрудника уходит два письма на один адрес.",
            False, settled=True, sources=sources),
    ]


def selftest() -> int:
    """Проверка, которая обязана сказать «нет» на здоровом бэклоге.

    Три пары должны найтись — по общему номеру записи, по одинаковому
    заголовку и по тексту; четыре найтись не должны — разные задачи одного
    робота, похожие только подписью, две коротких постановки на общую тему и
    две пары с задачей, уже закрытой причиной `duplicate`.

    Отдельно проверяется ненастроенный проект: без `task_sources` подпись
    робота не обрезается и роднит две разные его задачи — та самая пара из
    воздуха, ради которой обрезка и заведена. Прибор в этом состоянии обязан
    сказать о себе вслух.
    """
    sources = Sources(_SPEC)
    found = {p.key for p in find_dupes(_docs(sources))}
    failures = []
    for pair, why in (
        (("aa-0828", "bb-0294"), "общий номер записи"),
        (("aa-0473", "aa-0474"), "одинаковый заголовок"),
        (("aa-0756", "aa-0761"), "сходство текста"),
    ):
        if pair not in found:
            failures.append(f"не нашлась пара {pair[0]} ↔ {pair[1]} ({why})")
    for pair, why in (
        (("aa-0824", "aa-0828"), "подпись моста — не сходство"),
        (("aa-0131", "aa-0473"), "короткие постановки на общую тему"),
        (("aa-0744", "aa-0756"), "закрыта причиной duplicate — решение принято"),
        (("aa-0744", "aa-0761"), "закрыта причиной duplicate — решение принято"),
    ):
        if pair in found:
            failures.append(f"лишняя пара {pair[0]} ↔ {pair[1]}: {why}")

    # Ненастроенный проект: обрезки нет, подпись роднит две разные задачи моста.
    bare = find_dupes(_docs(NO_SOURCES))
    if ("aa-0824", "aa-0828") not in {p.key for p in bare}:
        failures.append("без task_sources подпись робота обязана давать "
                        "ложную пару — иначе контрольный случай ничего не ловит")
    if "task_sources" not in render(bare, 9, sources=NO_SOURCES):
        failures.append("без task_sources отчёт молчит о том, что признаков "
                        "осталось меньше")
    if "task_sources" in render([], 9, sources=Sources(_SPEC)):
        failures.append("настроенный проект получает лишнюю оговорку")

    for line in failures:
        print("✗ " + line)
    if failures:
        print(f"{len(failures)} расхождений")
        return 1
    print("три пары найдены; подпись робота и общая тема за дубль не приняты; "
          "ненастроенный проект говорит о себе вслух")
    return 0


if __name__ == "__main__":
    raise SystemExit(selftest())
