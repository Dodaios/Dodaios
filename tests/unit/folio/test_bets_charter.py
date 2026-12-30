"""The charter's word on a service a feature bet needs (#2359), held to a standard.

Per language of the interface: ordinary plain permissions in common words, each of which
must read as a yes, and prohibitions in varied forms outside the limits and the "not" list,
none of which may read as a yes (each is unclear, and the case waits for a plain line).
Every cue the reading knows has a prohibition here that it alone catches, so no cue can go
missing unnoticed (docs/folio.md, "Feature bets"). When in doubt a line is unclear, never a
yes.
"""

from __future__ import annotations

import pytest

from dodaios.folio import bets, charter

NEEDS = {"services": ["Redis"]}

#: Ordinary plain permissions, by language of the interface: each is a yes.
YES: dict[str, tuple[str, ...]] = {
    "en": (
        "The job queue runs on Redis.",
        "We use Redis for caching and rate limiting.",
        "Redis stores the exception reports.",
        "Redis keeps the sessions.",
        "Use Redis as the cache layer for the dropdown search.",
        "Background jobs are queued in Redis.",
        "Redis holds the rate counters for the API.",
        "The app caches rendered pages in Redis.",
        "Redis is our message broker.",
        "We rely on Redis for pub/sub between workers.",
        "Search results are cached in Redis for an hour.",
        "Redis powers the leaderboard.",
        "Every worker reads its jobs from Redis.",
        "Redis is the session store in production.",
        "Redis keeps short-lived tokens.",
        "The scheduler stores its locks in Redis.",
    ),
    "de": (
        "Die Warteschlange läuft auf Redis.",  # i18n-allow: a German line under test
        "Außerdem nutzen wir Redis für den Cache.",  # i18n-allow: a German line under test
        "Redis speichert die Sitzungen.",  # i18n-allow: a German line under test
        "Wir nutzen Redis als Cache für die Suche.",  # i18n-allow: a German line under test
        "Hintergrundaufgaben laufen über Redis.",  # i18n-allow: a German line under test
        "Redis hält die Zähler für das Ratenlimit.",  # i18n-allow: a German line under test
        "Die App legt fertige Seiten in Redis ab.",  # i18n-allow: a German line under test
        "Redis ist unser Nachrichtenbroker.",  # i18n-allow: a German line under test
        "Alle Worker holen ihre Aufträge aus Redis.",  # i18n-allow: a German line under test
        "Suchergebnisse liegen eine Stunde in Redis.",  # i18n-allow: a German line under test
        "Redis verwaltet die Bestenliste.",  # i18n-allow: a German line under test
        "Der Planer speichert seine Locks in Redis.",  # i18n-allow: a German line under test
        "Redis bewahrt kurzlebige Tokens auf.",  # i18n-allow: a German line under test
        "In Produktion ist Redis der Sitzungsspeicher.",  # i18n-allow: a German line under test
        "Die Dienste tauschen Nachrichten über Redis aus.",  # i18n-allow: a German line
        "Wir verwenden Redis für Pub/Sub.",  # i18n-allow: a German line under test
    ),
    "es": (
        "La cola de trabajos corre en Redis.",
        "Redis guarda al menos un día de caché.",
        "Usamos Redis para la caché y para limitar peticiones.",
        "Redis guarda las sesiones.",
        "Usamos Redis como caché de las búsquedas.",
        "Las tareas en segundo plano pasan por Redis.",
        "Redis lleva los contadores de la API.",
        "La aplicación guarda las páginas generadas en Redis.",
        "Redis es nuestro intermediario de mensajes.",
        "Cada trabajador lee sus tareas de Redis.",
        "Los resultados de búsqueda se guardan en Redis durante una hora.",
        "Redis mantiene la tabla de clasificación.",
        "El planificador guarda sus bloqueos en Redis.",
        "Redis conserva los tokens de corta duración.",
        "En producción, Redis es el almacén de sesiones.",
        "Redis hace la cola más rápida.",
    ),
    "pt": (
        "Os dados ficam no Redis, neste computador.",
        "O Redis guarda pelo menos um dia de cache.",
        "No Redis ficam as sessões.",
        "O Redis guarda as sessões.",
        "Usamos o Redis como cache das buscas.",
        "As tarefas em segundo plano passam pelo Redis.",
        "O Redis mantém os contadores da API.",
        "A aplicação guarda as páginas geradas no Redis.",
        "O Redis é o nosso intermediário de mensagens.",
        "Cada worker lê as suas tarefas do Redis.",
        "Os resultados de busca ficam no Redis durante uma hora.",
        "O Redis mantém o ranking dos jogadores.",
        "O agendador mantém os bloqueios em Redis.",
        "O Redis conserva os tokens de curta duração.",
        "Em produção, o Redis é o armazenamento de sessões.",
        "Os serviços comunicam-se através do Redis.",
    ),
    "zh": (
        "任务队列运行在Redis上。",
        "我们非常依赖Redis。",
        "无论何时都用 Redis 做缓存。",
        "Redis 不错，用它做队列。",
        "Redis 特别适合做缓存。",
        "Redis 存储不同类型的数据。",
        "Redis 负责缓存，未来也会用于队列。",
        "我们用 Redis 判断任务是否完成。",
        "Redis 保存会话。",
        "用 Redis 做缓存和限流。",
        "Redis 是免费的开源软件。",
        "Redis 用来存储会话和队列。",
        "后台任务通过 Redis 排队。",
        "搜索结果在 Redis 中缓存一小时。",
        "各个服务通过 Redis 交换消息。",
        "Redis 和 SQLite 分别保存缓存和笔记。",
    ),
}

#: Prohibitions outside the limits and the "not" list, by language: none is a yes. Each line
#: is caught by one cue alone, written after it (its family's first form, or the mark).
NO: dict[str, tuple[tuple[str, str], ...]] = {
    "en": (
        ("No Redis on this computer.", "no"),
        ("Redis is not part of this app.", "not"),
        ("Only non-Redis stores.", "non"),
        ("None of the servers, Redis included.", "none"),
        ("Neither Redis nor Memcached.", "neither"),
        ("Nothing here runs on Redis.", "nothing"),
        ("Nobody here needs Redis.", "nobody"),
        ("Redis runs nowhere in this project.", "nowhere"),
        ("Never Redis.", "never"),
        ("We cannot run Redis on laptops.", "cannot"),
        ("We don't run Redis.", "n't"),
        ("The app runs without Redis.", "without"),
        ("Files instead of Redis.", "instead"),
        ("Redis stays outside this project.", "outside"),
        ("Redis is out.", "out"),
        ("Redis is off the table.", "off"),
        ("We tried Redis, but it is too heavy here.", "but"),
        ("We would rather keep files than run Redis.", "rather"),
        ("Use files unless Redis is truly needed.", "unless"),
        ("Every store will do except Redis.", "except"),
        ("We decided against Redis.", "against"),
        ("The app stays Redis-free.", "free"),
        ("The app is Redis-less by design.", "less"),
        ("Fewer servers, so Redis goes.", "fewer"),
        ("Everything minus Redis.", "minus"),
        ("Zero Redis in production.", "zero"),
        ("Keep Redis away from production.", "away"),
        ("Apart from Redis, any store will do.", "apart"),
        ("Redis is to be avoided.", "avoid"),
        ("Redis is forbidden.", "forbid"),
        ("Redis is prohibited here.", "prohibit"),
        ("Redis is disallowed.", "disallow"),
        ("The team disapproves of Redis.", "disapprove"),
        ("Redis is excluded.", "exclude"),
        ("We refuse to run Redis.", "refuse"),
        ("Redis was rejected.", "reject"),
        ("Redis is deprecated here.", "deprecate"),
        ("Redis is discouraged.", "discourage"),
        ("Redis is restricted to tests.", "restrict"),
        ("SQLite replaced Redis.", "replace"),
        ("Redis was removed.", "remove"),
        ("We abandoned Redis.", "abandon"),
        ("Redis is blocked by policy.", "block"),
        ("We stopped using Redis.", "stop"),
        ("We dropped Redis last year.", "drop"),
        ("We ditched Redis.", "ditch"),
        ("The policy prevents Redis.", "prevent"),
        ("The servers lack Redis on purpose.", "lack"),
        ("Redis was retired.", "retire"),
        ("Redis was eliminated.", "eliminate"),
        ("Redis is outlawed here.", "outlaw"),
        ("Redis is unwanted.", "unwanted"),
        ("Redis is unacceptable.", "unacceptable"),
        ("Redis is unsupported.", "unsupported"),
        ("Redis is unapproved.", "unapproved"),
        ("Redis is unauthorized.", "unauthorized"),
        ("Redis is banned.", "ban"),
        ("Requests for Redis are denied.", "deny"),
        ("The team vetoed Redis.", "veto"),
        ("Redis is taboo.", "taboo"),
        ("Use no Redis anywhere.", "no"),
    ),
    "de": (
        ("Redis wird nicht genutzt.", "nicht"),  # i18n-allow: a German line under test
        ("Nichts hier läuft auf Redis.", "nichts"),  # i18n-allow: a German line under test
        ("Kein Redis auf diesem Rechner.", "kein"),  # i18n-allow: a German line under test
        ("Redis kommt nie in Frage.", "nie"),  # i18n-allow: a German line under test
        ("Niemand hier braucht Redis.", "niemand"),  # i18n-allow: a German line under test
        ("Redis läuft nirgends.", "nirgends"),  # i18n-allow: a German line under test
        ("Weder Redis noch Memcached.", "weder"),  # i18n-allow: a German line under test
        ("Die App läuft ohne Redis.", "ohne"),  # i18n-allow: a German line under test
        ("Dateien statt Redis.", "statt"),  # i18n-allow: a German line under test
        ("Redis wäre schnell, aber zu schwer.", "aber"),  # i18n-allow: a German line under test
        ("Die App bleibt Redis-frei.", "frei"),  # i18n-allow: a German line under test
        ("Redis fliegt raus.", "raus"),  # i18n-allow: a German line under test
        ("Redis ist tabu.", "tabu"),  # i18n-allow: a German line under test
        ("Zu Redis sagen wir nein.", "nein"),  # i18n-allow: a German line under test
        ("Redis ist verboten.", "verbieten"),  # i18n-allow: a German line under test
        ("Redis ist untersagt.", "untersagen"),  # i18n-allow: a German line under test
        ("Redis wird vermieden.", "vermeiden"),  # i18n-allow: a German line under test
        ("Redis ist ausgeschlossen.", "ausschliessen"),  # i18n-allow: a German line under test
        ("Jeder Speicher außer Redis ist recht.", "ausser"),  # i18n-allow: a German line
        ("Alle Dienste mit Ausnahme von Redis.", "ausnahme"),  # i18n-allow: a German line
        ("Wir verzichten auf Redis.", "verzichten"),  # i18n-allow: a German line under test
        ("Redis ist unzulässig.", "unzulassig"),  # i18n-allow: a German line under test
        ("Redis ist unerwünscht.", "unerwunscht"),  # i18n-allow: a German line under test
        ("Redis wurde abgelehnt.", "ablehnen"),  # i18n-allow: a German line under test
        ("Redis wurde entfernt.", "entfernen"),  # i18n-allow: a German line under test
        ("SQLite ersetzt Redis.", "ersetzen"),  # i18n-allow: a German line under test
        ("Redis wurde verworfen.", "verwerfen"),  # i18n-allow: a German line under test
        ("Redis ist gesperrt.", "sperren"),  # i18n-allow: a German line under test
        ("Redis wurde abgeschafft.", "abschaffen"),  # i18n-allow: a German line under test
        ("Redis wird weggelassen.", "weglassen"),  # i18n-allow: a German line under test
        ("Die Richtlinie verhindert Redis.", "verhindern"),  # i18n-allow: a German line
    ),
    "es": (
        ("Redis no se usa aquí.", "no"),
        ("Ni Redis ni Memcached.", "ni"),
        ("Nada de Redis.", "nada"),
        ("Nadie aquí necesita Redis.", "nadie"),
        ("Redis nunca.", "nunca"),
        ("Jamás usaremos Redis.", "jamas"),
        ("Ningún servidor como Redis.", "ningun"),
        ("La aplicación funciona sin Redis.", "sin"),
        ("Redis tampoco.", "tampoco"),
        ("Redis es rápido, pero aquí sobra.", "pero"),
        ("Cualquier almacén menos Redis.", "menos"),
        ("Cualquier almacén salvo Redis.", "salvo"),
        ("Todo vale excepto Redis.", "excepto"),
        ("Redis queda fuera.", "fuera"),
        ("La aplicación queda libre de Redis.", "libre"),
        ("Archivos en lugar de Redis.", "en_lugar_de"),
        ("Archivos en vez de Redis.", "en_vez_de"),
        ("Dejamos de usar Redis.", "dejar_de"),
        ("Evitamos Redis.", "evitar"),
        ("Redis está prohibido.", "prohibir"),
        ("Redis queda excluido.", "excluir"),
        ("Redis fue rechazado.", "rechazar"),
        ("Redis fue eliminado.", "eliminar"),
        ("SQLite reemplaza a Redis.", "reemplazar"),
        ("SQLite sustituye a Redis.", "sustituir"),
        ("La política impide Redis.", "impedir"),
        ("Redis está restringido a pruebas.", "restringir"),
        ("Prescindimos de Redis.", "prescindir"),
        ("Redis fue retirado.", "retirar"),
        ("Abandonamos Redis.", "abandonar"),
        ("Redis está vetado.", "vetar"),
    ),
    "pt": (
        ("Não usar Redis.", "nao"),
        ("Nem Redis nem Memcached.", "nem"),
        ("Jamais usaremos o Redis.", "jamais"),
        ("Nenhum servidor como o Redis.", "nenhum"),
        ("Ninguém aqui precisa do Redis.", "ninguem"),
        ("A aplicação funciona sem Redis.", "sem"),
        ("O Redis tampouco.", "tampouco"),
        ("O Redis é rápido, mas pesado demais.", "mas"),
        ("Qualquer armazenamento exceto o Redis.", "exceto"),
        ("O Redis fica fora.", "fora"),
        ("A aplicação fica livre do Redis.", "livre"),
        ("Ficheiros em vez de Redis.", "em_vez_de"),
        ("Ficheiros ao invés de Redis.", "ao_inves_de"),
        ("Ficheiros em lugar de Redis.", "em_lugar_de"),
        ("Vamos deixar de usar o Redis.", "deixar_de"),
        ("O Redis é proibido.", "proibir"),
        ("O Redis foi rejeitado.", "rejeitar"),
        ("Recusamos o Redis.", "recusar"),
        ("O Redis foi removido.", "remover"),
        ("O SQLite substitui o Redis.", "substituir"),
        ("Dispensamos o Redis.", "dispensar"),
        ("Evitamos o Redis.", "evitar"),
        ("O Redis foi excluído.", "excluir"),
    ),
    "zh": (
        ("不使用Redis。", "不"),
        ("这里没有 Redis。", "没"),
        ("這裡沒有 Redis。", "沒"),
        ("部署中无 Redis。", "无"),
        ("部署中無 Redis。", "無"),
        ("Redis 并非必需。", "非"),
        ("别用 Redis。", "别"),
        ("別用 Redis。", "別"),
        ("请勿使用 Redis。", "勿"),
        ("禁止使用 Redis。", "禁"),
        ("以免依赖 Redis。", "免"),
        ("我们避开 Redis。", "避"),
        ("除 Redis 外都可以。", "除"),
        ("拒绝使用 Redis。", "拒"),
        ("已弃用 Redis。", "弃"),
        ("已棄用 Redis。", "棄"),
        ("用 SQLite 替换 Redis。", "替"),
        ("停用 Redis。", "停"),
        ("删掉 Redis。", "删"),
        ("刪掉 Redis。", "刪"),
        ("Redis 未获批准。", "未"),
        ("Redis 方案被否决。", "否"),
        ("莫用 Redis。", "莫"),
        ("去掉 Redis。", "去掉"),
        ("Redis 以外的存储都行。", "以外"),
        ("Redis 之外的一切都行。", "之外"),
    ),
}
LANGS = tuple(YES)


@pytest.mark.parametrize("lang", LANGS)
def test_the_standard_holds_fifteen_of_each_in_every_language(lang: str) -> None:
    assert len(YES[lang]) >= 15 and len(NO[lang]) >= 15


@pytest.mark.parametrize("lang", LANGS)
def test_every_ordinary_permission_is_a_yes(lang: str) -> None:
    for line in YES[lang]:
        assert charter.cues(line, "Redis") == [], line
        for section in ("audience", "jobs", "principles"):
            assert bets.charter_refusal(NEEDS, {section: [line]}) == "", (section, line)


@pytest.mark.parametrize("lang", LANGS)
def test_no_prohibition_is_a_yes_beside_a_plain_line_or_alone(lang: str) -> None:
    for line, cue in NO[lang]:
        assert charter.cues(line, "Redis") == [cue], line
        assert bets.charter_refusal(NEEDS, {"principles": [line]}) == "bet_service_unclear"
        beside = {"jobs": ["The job queue runs on Redis."], "principles": [line]}
        assert bets.charter_refusal(NEEDS, beside) == "bet_service_unclear", line
        assert bets.charter_refusal(NEEDS, {"limits": [line]}) == "bet_crosses_limit"


def test_every_cue_has_a_prohibition_it_alone_catches() -> None:
    """So a cue that goes missing from the reading turns that prohibition into a yes."""
    caught = {cue for lines in NO.values() for _line, cue in lines}
    families = {family.split()[0] for held in charter._CUES.values() for family in held}
    assert families | {"n't"} | set(charter._ZH_CUES) <= caught


def test_a_cue_is_a_whole_word_of_one_family_only() -> None:
    forms = [form for held in charter._CUES.values() for f in held for form in f.split()]
    assert len(forms) == len(set(forms))
    for line in (
        "Use Redis for the dropdown search.",
        "Redis stores the exception reports.",
        "We use Redis for rate limiting.",
        "Notifications go through Redis.",
        "Redis keeps the knotty counters.",
    ):
        assert charter.cues(line, "Redis") == [], line


@pytest.mark.parametrize(
    ("service", "line"),
    [
        ("Dropbox", "Files sync through Dropbox."),
        ("Exceptionless", "Errors are reported to Exceptionless."),
        ("Stoplight", "API docs live in Stoplight."),
        ("Dropwizard", "The service runs on Dropwizard."),
        ("Remove.bg", "Images go through Remove.bg."),
        ("Nothing", "Nothing hosts the landing page."),
    ],
)
def test_a_service_is_read_without_its_own_name(service: str, line: str) -> None:
    needs = {"services": [service]}
    assert bets.charter_refusal(needs, {"principles": [line]}) == ""
    cued = {"principles": [f"We don't use {service}."]}
    assert bets.charter_refusal(needs, cued) == "bet_service_unclear"


def test_at_least_is_no_cue_and_unless_is_one() -> None:
    for line in (
        "Redis keeps at least a day of cache.",
        "Redis guarda por lo menos un día.",
        "O Redis guarda ao menos um dia.",
    ):
        assert not charter.may_negate(line, "Redis"), line
    assert charter.may_negate("Redis, a menos que falte memoria.", "Redis")
    assert charter.may_negate("Redis não guarda menos de um dia.", "Redis")


def test_the_chinese_words_that_say_no_no_hold_a_mark_and_read_plain() -> None:
    for word in charter._ZH_PLAIN:
        assert any(mark in word for mark in charter._ZH_CUES), word
        assert not charter.may_negate(f"Redis {word}。", "Redis"), word
    assert charter.may_negate("Redis 非常不好。", "Redis"), "a no beside a plain word"


def test_a_line_names_a_service_as_a_whole_name() -> None:
    assert not charter.names("We use PostgreSQL.", "SQL")
    assert not charter.names("We use SQLite.", "SQL")
    assert charter.names("SQL holds the notes.", "SQL")
