from __future__ import annotations

from typing import Any


def success_response(data: Any = None, msg: str = "success", code: int = 200) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": code, "msg": msg}
    if data is not None:
        payload["data"] = data
    return payload
