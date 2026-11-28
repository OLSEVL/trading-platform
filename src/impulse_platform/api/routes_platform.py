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
    """Сохраняет JSON в platform_settings и сразу применяет к feather-архиву."""
    prefs = request.app.state.repo.save_platform_settings(payload or {})
    apply_to_archive(request.app.state.archive, prefs)
    return prefs
