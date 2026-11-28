"""Short error descriptions suitable for a QQ group message."""

from __future__ import annotations

import re


def describe_error(exc: Exception) -> str:
    detail = " ".join(str(exc).split())
    detail = re.sub(r"(?i)\bbearer\s+\S+", "Bearer [已隐藏]", detail)
    detail = re.sub(
        r"(?i)\b(authorization|token|secret|api[_-]?key)\s*[:=]\s*\S+",
        r"\1=[已隐藏]",
        detail,
    )
    return f"{type(exc).__name__}: {detail[:240] or '未提供错误详情'}"
