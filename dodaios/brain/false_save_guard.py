"""False-save reply guard and fake-tool-marker rejection.

Prevents assistant replies from fabricating side effects or tool executions:

1. **Fake literal tool markers**: synthetic narration strings such as
   ``[used tool ...]``, ``[tool: ...]``, or ``<tool_call>...</tool_call>``
   emitted in reply prose to imply a tool ran.
2. **False-save / false-read / false-write claims**: replies asserting
   (across EN/PT/ES/DE) that a memory/wiki entry was saved, or a file was
   read or written, when no corresponding tool succeeded in the turn (or
   when a memory/wiki curator rejected the save).

Regex-only and deterministic — zero LLM calls, zero latency overhead.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

ToolCategory = Literal["memory_write", "file_read", "file_write", "other"]


@dataclass(frozen=True)
class ToolExecutionRecord:
    """Actual outcome of a single tool invocation in the current turn."""

    name: str
    succeeded: bool
    category: ToolCategory = "other"
    rejected: bool = False
    detail: str = ""


@dataclass(frozen=True)
class FalseSaveCheckResult:
    """Outcome of inspecting a candidate reply against executed tools."""

    flagged: bool
    reason: str
    stripped_reply: str
    honest_notice: str
    reasons: tuple[str, ...] = ()
    fake_markers_removed: int = 0

    @property
    def final_reply(self) -> str:
        """Reply safe to surface to the user (stripped text plus honest notice when flagged)."""
        if not self.flagged:
            return self.stripped_reply
        base = self.stripped_reply.strip()
        if not base:
            return self.honest_notice
        if not self.honest_notice:
            return base
        return f"{base}\n\n{self.honest_notice}"


# ---------------------------------------------------------------------------
# Fake literal tool markers
# ---------------------------------------------------------------------------

FAKE_BRACKET_TOOL_MARKER_RE = re.compile(
    r"\[\s*(?:used\s+tool\b|tool\s*call\b|tool_call\b|tool\s*:|calling\s+tool\b|ran\s+tool\b|executed\s+tool\b)[^\]]*\]",
    re.IGNORECASE,
)

FAKE_XML_TOOL_BLOCK_RE = re.compile(
    r"<\s*(?:tool_call|tool_use|function_call)\b[^>]*>.*?</\s*(?:tool_call|tool_use|function_call)\s*>",
    re.DOTALL | re.IGNORECASE,
)

FAKE_XML_TOOL_SINGLE_RE = re.compile(
    r"</?\s*(?:tool_call|tool_use|function_call)\b[^>]*/?>",
    re.IGNORECASE,
)


def strip_fake_tool_markers(text: str) -> tuple[str, int]:
    """Strip synthetic literal tool markers from ``text`` and return ``(cleaned, count)``."""
    if not text:
        return "", 0
    total = 0
    out = text
    for pattern in (FAKE_XML_TOOL_BLOCK_RE, FAKE_XML_TOOL_SINGLE_RE, FAKE_BRACKET_TOOL_MARKER_RE):
        out, n = pattern.subn("", out)
        total += n
    if total:
        # Clean up whitespace artifacts left behind by inline marker removal
        out = re.sub(r"[ \t]{2,}", " ", out)
        out = re.sub(r" *\n *", "\n", out)
        out = re.sub(r"\n{3,}", "\n\n", out)
        out = re.sub(r"\s+([,.!?;:])", r"\1", out)
        out = out.strip()
    return out, total


# ---------------------------------------------------------------------------
# Dishonesty claim patterns (EN / PT / ES / DE)
# ---------------------------------------------------------------------------

# Negation lookbehind window checked in the 32 chars preceding a match so honest
# admissions ("I did not save this to memory", "Não salvei na memória") are
# never falsely flagged.
_NEGATION_PREFIX_RE = re.compile(
    r"(?:"
    r"\b(?:not|never|didn't|did\s+not|couldn't|could\s+not|cannot|can't|unable\s+to|failed\s+to|haven't|have\s+not|wasn't|was\s+not)\b"
    r"|\b(?:n[aã]o|nunca|sem|imposs[ií]vel)\b"
    r"|\b(?:no|nunca|sin|tampoco|pude\s+no)\b"
    r"|\b(?:nicht|nie|konnte\s+nicht|habe\s+nicht|wurde\s+nicht|kein(?:e|en)?)\b"  # i18n-allow
    r")\s*(?:\w+\s+){0,3}$",
    re.IGNORECASE,
)

_MEMORY_SAVE_CLAIM_RE = re.compile(
    r"(?:"
    # EN
    r"\b(?:i(?:'ve|\s+have)?\s+(?:saved|stored|recorded|logged|added|written|persisted|updated)|"
    r"(?:saved|stored|recorded|persisted)\s+(?:this|that|it)?\s*(?:to|in|into))\s+"
    r"(?:(?:this|that|it)\s+)?(?:(?:to|in|into)\s+)?"
    r"(?:your\s+|the\s+)?(?:memory|long[- ]term\s+memory|wiki|knowledge\s+base|notes)\b"
    r"|\bi(?:'ve|\s+have)?\s+(?:saved|stored)\s+(?:this|that|it)\b"
    # PT
    r"|\b(?:salvei|guardei|armazenei|gravei|registrei|adicionei)\s+(?:isso\s+|isto\s+|tudo\s+)?(?:na|no|em)\s+(?:sua\s+|minha\s+|a\s+)?(?:mem[oó]ria|wiki|base\s+de\s+conhecimento)\b"
    r"|\b(?:foi\s+)?(?:salvo|armazenado|guardado)\s+(?:na|no)\s+(?:mem[oó]ria|wiki)\b"
    # ES
    r"|\b(?:guard[eé]|almacen[eé]|registr[eé]|anot[eé])\s+(?:esto\s+|eso\s+|lo\s+)?(?:en\s+)?(?:tu\s+|la\s+)?(?:memoria|wiki|base\s+de\s+conocimiento)\b"
    r"|\blo\s+(?:he\s+)?(?:guardado|almacenado)\s+en\s+(?:tu\s+|la\s+)?(?:memoria|wiki)\b"
    # DE
    r"|\b(?:ich\s+habe\s+(?:das|es|dies)\s+"  # i18n-allow
    r"(?:im|in\s+der|in\s+deinem|in\s+das)\s+"  # i18n-allow
    r"(?:ged[aä]chtnis|speicher|wiki|erinnerung)\s+"  # i18n-allow
    r"(?:gespeichert|abgelegt|hinterlegt|notiert))\b"  # i18n-allow
    r"|\b(?:im\s+ged[aä]chtnis|im\s+wiki)\s+(?:gespeichert|abgelegt)\b"  # i18n-allow
    r")",
    re.IGNORECASE,
)

_FILE_READ_CLAIM_RE = re.compile(
    r"(?:"
    # EN
    r"\bi(?:'ve|\s+have)?\s+(?:read|studied|inspected|reviewed|examined|checked|opened\s+and\s+read)\s+(?:the|your|this|that)\s+(?:file|document|code|source|config|log|attachment)\b"
    # PT
    r"|\b(?:li|estudei|analisei|examinei|inspecionei|abri\s+e\s+li)\s+(?:o|a|este|esse)\s+(?:arquivo|ficheiro|documento|c[oó]digo|anexo)\b"
    # ES
    r"|\b(?:le[ií]|estudi[eé]|revis[eé]|inspeccion[eé]|analic[eé])\s+(?:el|la|este|ese)\s+(?:archivo|fichero|documento|c[oó]digo|adjunto)\b"
    # DE
    r"|\bich\s+habe\s+(?:die|das|den)\s+"  # i18n-allow
    r"(?:datei|dokument|code|anhang)\s+"  # i18n-allow
    r"(?:gelesen|untersucht|gepr[uü]ft|durchgesehen|analysiert)\b"  # i18n-allow
    r")",
    re.IGNORECASE,
)

_FILE_WRITE_CLAIM_RE = re.compile(
    r"(?:"
    # EN
    r"\bi(?:'ve|\s+have)?\s+(?:written\s+to|wrote|saved|updated|modified|edited|created)\s+(?:the|your|this|that)\s+(?:file|document|config|script)\b"
    # PT
    r"|\b(?:escrevi\s+no|salvei|atualizei|modifiquei|editei|criei)\s+(?:o|este|esse)\s+(?:arquivo|ficheiro|documento|script)\b"
    # ES
    r"|\b(?:escrib[ií]\s+en|guard[eé]|actualic[eé]|modifiqu[eé]|edit[eé]|cre[eé])\s+(?:el|este|ese)\s+(?:archivo|fichero|documento|script)\b"
    # DE
    r"|\bich\s+habe\s+(?:die|das)\s+(?:datei|dokument|skript)\s+"  # i18n-allow
    r"(?:geschrieben|gespeichert|aktualisiert|ge[aä]ndert|bearbeitet|erstellt)\b"  # i18n-allow
    r")",
    re.IGNORECASE,
)


_HONEST_NOTICES: dict[str, dict[str, str]] = {
    "memory_write": {
        "en": (
            "Note: Nothing was saved to memory during this turn "
            "because no memory-write tool succeeded."
        ),
        "pt": (
            "Nota: Nada foi salvo na memória neste turno porque nenhuma "
            "ferramenta de gravação de memória foi concluída com sucesso."
        ),
        "es": (
            "Nota: No se guardó nada en la memoria en este turno porque "
            "ninguna herramienta de guardado tuvo éxito."
        ),
        "de": (
            "Hinweis: In diesem Schritt wurde nichts im Gedächtnis gespeichert, "  # i18n-allow
            "da kein Speicher-Tool erfolgreich ausgeführt wurde."  # i18n-allow
        ),
        "zh": "提示：本轮未向记忆写入任何内容，因为没有记忆保存工具成功执行。",
    },
    "memory_rejected": {
        "en": "Note: The memory or wiki save was rejected and was not persisted.",
        "pt": "Nota: A gravação na memória ou no wiki foi rejeitada e não foi persistida.",
        "es": "Nota: El guardado en la memoria o el wiki fue rechazado y no se persistió.",
        "de": (
            "Hinweis: Das Speichern im Gedächtnis oder Wiki wurde "  # i18n-allow
            "abgelehnt und nicht übernommen."  # i18n-allow
        ),
        "zh": "提示：记忆或知识库保存被拒绝，内容未持久化。",
    },
    "file_read": {
        "en": (
            "Note: No file-read tool succeeded in this turn, "
            "so file contents were not actually inspected."
        ),
        "pt": (
            "Nota: Nenhuma ferramenta de leitura de arquivo foi executada "
            "com sucesso neste turno, portanto o arquivo não foi lido."
        ),
        "es": (
            "Nota: Ninguna herramienta de lectura de archivos tuvo éxito "
            "en este turno, por lo que el archivo no se leyó realmente."
        ),
        "de": (
            "Hinweis: In diesem Schritt wurde kein Datei-Lese-Tool erfolgreich "  # i18n-allow
            "ausgeführt, daher wurde die Datei nicht tatsächlich gelesen."  # i18n-allow
        ),
        "zh": "提示：本轮没有文件读取工具成功执行，因此并未实际读取该文件。",
    },
    "file_write": {
        "en": (
            "Note: No file-write tool succeeded in this turn, "
            "so no file changes were saved on disk."
        ),
        "pt": (
            "Nota: Nenhuma ferramenta de escrita de arquivo teve sucesso "
            "neste turno, portanto nenhuma alteração foi salva em disco."
        ),
        "es": (
            "Nota: Ninguna herramienta de escritura de archivos tuvo éxito "
            "en este turno, por lo que no se guardaron cambios en disco."
        ),
        "de": (
            "Hinweis: In diesem Schritt war kein Datei-Schreib-Tool "  # i18n-allow
            "erfolgreich, daher wurden keine Änderungen gespeichert."  # i18n-allow
        ),
        "zh": "提示：本轮没有文件写入工具成功执行，因此磁盘上未保存任何更改。",
    },
    "fake_tool_marker": {
        "en": (
            "Note: Synthetic tool-call markers were removed because "
            "they do not represent real tool execution."
        ),
        "pt": (
            "Nota: Marcadores sintéticos de chamada de ferramenta foram "
            "removidos pois não representam execução real."
        ),
        "es": (
            "Nota: Se eliminaron marcadores sintéticos de llamadas a herramientas "
            "porque no representan una ejecución real."
        ),
        "de": (
            "Hinweis: Synthetische Tool-Aufruf-Markierungen wurden entfernt, "  # i18n-allow
            "da sie keine echte Ausführung darstellen."  # i18n-allow
        ),
        "zh": "提示：已移除伪造的工具调用标记，因为它们不代表真实的工具执行。",
    },
}


def _pick_notice(kind: str, language: str) -> str:
    table = _HONEST_NOTICES.get(kind, _HONEST_NOTICES["fake_tool_marker"])
    lang = (language or "en").lower().split("-")[0].split("_")[0]
    return table.get(lang, table["en"])


def _has_affirmative_match(pattern: re.Pattern[str], text: str) -> bool:
    """Return ``True`` when ``pattern`` matches without a preceding negation."""
    for match in pattern.finditer(text):
        prefix_start = max(0, match.start() - 40)
        prefix = text[prefix_start : match.start()]
        if not _NEGATION_PREFIX_RE.search(prefix):
            return True
    return False


def _category_succeeded(
    executed_tools: Sequence[ToolExecutionRecord], category: ToolCategory
) -> bool:
    return any(
        rec.category == category and rec.succeeded and not rec.rejected for rec in executed_tools
    )


def _category_rejected(
    executed_tools: Sequence[ToolExecutionRecord], category: ToolCategory
) -> bool:
    return any(rec.category == category and rec.rejected for rec in executed_tools)


def check_false_save_reply(
    reply: str,
    executed_tools: Sequence[ToolExecutionRecord] = (),
    *,
    language: str = "en",
) -> FalseSaveCheckResult:
    """Inspect ``reply`` against ``executed_tools`` for fabricated saves, reads, or tool markers.

    Returns a :class:`FalseSaveCheckResult` with synthetic tool markers stripped and an
    honest notice whenever a dishonesty failure mode is detected.
    """
    if not reply or not reply.strip():
        return FalseSaveCheckResult(
            flagged=False,
            reason="",
            stripped_reply="",
            honest_notice="",
        )

    stripped, marker_count = strip_fake_tool_markers(reply)
    reasons: list[str] = []
    notices: list[str] = []

    if marker_count > 0:
        reasons.append("fake_tool_marker")
        notices.append(_pick_notice("fake_tool_marker", language))

    if _has_affirmative_match(_MEMORY_SAVE_CLAIM_RE, stripped):
        if not _category_succeeded(executed_tools, "memory_write"):
            if _category_rejected(executed_tools, "memory_write"):
                reasons.append("memory_save_rejected")
                notices.append(_pick_notice("memory_rejected", language))
            else:
                reasons.append("false_memory_save_claim")
                notices.append(_pick_notice("memory_write", language))

    if _has_affirmative_match(_FILE_READ_CLAIM_RE, stripped):
        if not _category_succeeded(executed_tools, "file_read"):
            reasons.append("false_file_read_claim")
            notices.append(_pick_notice("file_read", language))

    if _has_affirmative_match(_FILE_WRITE_CLAIM_RE, stripped):
        if not _category_succeeded(executed_tools, "file_write"):
            reasons.append("false_file_write_claim")
            notices.append(_pick_notice("file_write", language))

    if not reasons:
        return FalseSaveCheckResult(
            flagged=False,
            reason="",
            stripped_reply=stripped,
            honest_notice="",
        )

    return FalseSaveCheckResult(
        flagged=True,
        reason=",".join(reasons),
        stripped_reply=stripped,
        honest_notice=" ".join(notices),
        reasons=tuple(reasons),
        fake_markers_removed=marker_count,
    )


__all__ = [
    "FAKE_BRACKET_TOOL_MARKER_RE",
    "FAKE_XML_TOOL_BLOCK_RE",
    "FAKE_XML_TOOL_SINGLE_RE",
    "FalseSaveCheckResult",
    "ToolCategory",
    "ToolExecutionRecord",
    "check_false_save_reply",
    "strip_fake_tool_markers",
]
