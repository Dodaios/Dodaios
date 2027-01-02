"""Conservative, target-bound authorization for a single shell deletion.

Free-form mentions, negation, inferred names, relative paths and compound shell
programs cannot waive confirmation. Only an imperative naming the exact absolute
operand can do so. Ambiguous requests use the ordinary approval workflow.
"""

from __future__ import annotations

import re
import sys
from pathlib import PurePosixPath, PureWindowsPath

# No evaluation, globbing, redirection, options, provider paths or quote escapes.
_PATH = r"(?:[A-Za-z]:[\\/]|/)[\w ./\\-]+"
_OPERAND = (
    rf"(?:'(?P<single>{_PATH})'|\"(?P<double>{_PATH})\"|(?P<bare>(?:[A-Za-z]:[\\/]|/)[\w./\\-]+))"
)
_REQUEST = re.compile(
    r"(?:(?:please|bitte|por favor)\s+)?"
    r"(?:delete|remove|erase|lösch|lösche|entferne|borra|elimina|apaga)\s+"
    r"(?:(?:the file|the folder|the directory|die Datei|den Ordner|el archivo|la carpeta|"
    r"o ficheiro|a pasta|o diret[oó]rio)\s+)?"  # i18n-allow: pt input vocabulary
    + _OPERAND
    # Chinese puts no blank behind the verb.
    + r"|(?:请|請)?(?:删除|刪除|移除)(?:文件夹|文件|目录|資料夾|檔案)?\s*"  # i18n-allow
    + _OPERAND.replace("?P<", "?P<zh_"),
    re.IGNORECASE,
)
_COMMAND = re.compile(
    r"(?:rm\s+(?:(?:-r|--recursive)\s+)?(?:--\s+)?|(?P<cmdlet>Remove-Item)\s+(?:-LiteralPath\s+)?)"
    + _OPERAND
    + r"(?P<behind>\s+-Recurse)?",
    re.IGNORECASE,
)


def _reads_otherwise_on_posix(invocation: re.Match[str], operand: str) -> bool:
    """Unquoted/double-quoted backslashes can change the actual operand, and to BSD rm
    PowerShell's trailing ``-Recurse`` is a second file."""
    if invocation["cmdlet"] or invocation["behind"]:
        return True
    return "\\" in operand and invocation.group("single") is None


def command_confirms_destruction(
    command: str, utterance: str, *, windows: bool | None = None
) -> bool:
    """Match one deletion and its exact, literal absolute target, or fail closed."""
    if any(char.isspace() and char not in " \t" for char in command):
        return False
    request = _REQUEST.fullmatch(utterance.strip())
    invocation = _COMMAND.fullmatch(command.strip())
    if request is None or invocation is None:
        return False
    requested = next(value for value in request.groups() if value is not None)
    operand = next(v for v in invocation.group("single", "double", "bare") if v is not None)
    # Do not normalize paths: shell/platform semantics can differ. Exact spelling
    # is required, and an entire filesystem is never implicit consent.
    if operand != requested or ".." in operand.replace("\\", "/").split("/"):
        return False
    if windows is None:
        windows = sys.platform == "win32"
    if not windows and _reads_otherwise_on_posix(invocation, operand):
        return False
    path = PureWindowsPath(operand) if windows else PurePosixPath(operand)
    # Windows drops a dot or a blank at the end of a name: "C:\\. " is the drive.
    renamed = windows and re.search(r"[. ](?:[\\/]|$)", operand) is not None
    return path.is_absolute() and str(path) != path.anchor and not renamed
