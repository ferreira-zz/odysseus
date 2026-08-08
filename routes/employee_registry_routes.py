"""Authenticated, read-only GNXEZ employee registry routes."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request

from core.middleware import require_admin
from src.app_helpers import serve_html_with_nonce
from src.employee_registry import EmployeeRegistryError, EmployeeRegistryService

STATIC_EMPLOYEE_PAGE = Path(__file__).resolve().parents[1] / "static" / "employees.html"


def _raise_http(exc: EmployeeRegistryError) -> None:
    detail: dict[str, Any] = {"message": str(exc)}
    detail.update(exc.details)
    raise HTTPException(status_code=exc.status_code, detail=detail)


def setup_employee_registry_routes(service: EmployeeRegistryService) -> APIRouter:
    router = APIRouter(tags=["employee-registry"])

    @router.get("/employees")
    async def employee_registry_page(request: Request):
        require_admin(request)
        return serve_html_with_nonce(request, str(STATIC_EMPLOYEE_PAGE))

    @router.get("/api/employees/hierarchy")
    async def employee_hierarchy(request: Request):
        require_admin(request)
        try:
            return service.hierarchy()
        except EmployeeRegistryError as exc:
            _raise_http(exc)

    @router.get("/api/employees")
    async def employees(
        request: Request,
        q: str | None = Query(default=None, max_length=100),
        company: str | None = Query(default=None, max_length=100),
        tier: str | None = Query(default=None, max_length=30),
        runtime: str | None = Query(default=None, pattern="^(codex|claude|gemini)$"),
    ):
        require_admin(request)
        try:
            items = service.list_identities(q=q, company=company, tier=tier, runtime=runtime)
            return {"items": items, "count": len(items)}
        except EmployeeRegistryError as exc:
            _raise_http(exc)

    @router.get("/api/employees/{identity_id}")
    async def employee_detail(request: Request, identity_id: str):
        require_admin(request)
        try:
            return service.get_identity(identity_id)
        except EmployeeRegistryError as exc:
            _raise_http(exc)

    @router.get("/api/employee-projects")
    async def employee_projects(request: Request):
        require_admin(request)
        try:
            items = service.projects()
            return {"items": items, "count": len(items)}
        except EmployeeRegistryError as exc:
            _raise_http(exc)

    @router.get("/api/employee-adapters/status")
    async def employee_adapter_status(request: Request):
        require_admin(request)
        try:
            return service.adapter_status()
        except EmployeeRegistryError as exc:
            _raise_http(exc)

    @router.get("/api/model-policy")
    async def model_policy(request: Request):
        require_admin(request)
        try:
            return service.model_policy()
        except EmployeeRegistryError as exc:
            _raise_http(exc)

    @router.get("/api/employee-registry/status")
    async def registry_status(request: Request):
        require_admin(request)
        return service.status()

    @router.post("/api/employee-registry/sync-preview")
    async def registry_sync_preview(request: Request):
        require_admin(request)
        try:
            return service.preview()
        except EmployeeRegistryError as exc:
            _raise_http(exc)

    return router
