"""Общие настройки платформы (не привязаны к боту)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request

from impulse_platform.prefs import apply_to_archive

router = APIRouter(tags=["platform"])


@router.get("/platform/settings")
def get_platform_settings(request: Request) -> dict[str, Any]:
    return request.app.state.repo.get_platform_settings()


@router.put("/platform/settings")
def put_platform_settings(request: Request, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Сохраняет JSON в platform_settings и сразу применяет к feather-архиву.

    Частичный PUT мержится с текущими prefs, чтобы ui_font_size_px не затирал history_days и наоборот.
    """
    incoming = payload if isinstance(payload, dict) else {}
    merged = {**request.app.state.repo.get_platform_settings(), **incoming}
    prefs = request.app.state.repo.save_platform_settings(merged)
    apply_to_archive(request.app.state.archive, prefs)
    return prefs
