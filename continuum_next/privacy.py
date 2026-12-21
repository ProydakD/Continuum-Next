"""Локальная предосторожность перед сохранением внешних данных."""

import re

_SECRET = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----"
    r"|(?<![\w-])(?:sk-|gh[pousr]_|github_pat_|glpat-|xox[baprs]-)[\w-]{16,}"
    r"|\b[a-z][a-z0-9+.-]{0,20}://[^/:@\s]+:[^/@\s]+@"
    r"|\b(?:Bearer|Authorization\s*:\s*Basic)\s+[a-z0-9._~+/-]{6,}"
    r"|\b(?:[a-z][\w-]{0,64}[_-])?(?:password|passwd|api[_-]?key|token|secret|пароль)"
    r"""\b["']?\s*[:=]\s*["']?(?!(?:null|none|true|false|redacted|os\.getenv|process\.env)\b)"""
    r"""[^\s"'<$*\[{},;]{4,}"""
    r"|(?:^|[\\/])\.env(?:\.[\w.-]+)?(?::\d+|#L\d+)?$",
    re.IGNORECASE | re.MULTILINE,
)


def contains_secret(text: str) -> bool:
    """Эвристика для явных секретов и файлов .env, не гарантия обезличивания.

    Учебная строка с паролем или путь к .env.example тоже могут вызвать отказ.
    """
    return bool(_SECRET.search(text))
