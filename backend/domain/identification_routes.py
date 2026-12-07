"""Identify the lot of an unlabelled can from its drop-test readings."""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import identification
from domain.contracts import (
    IdentificationCaseInput,
    IdentificationConfirmInput,
    IdentificationDropInput,
)

router = APIRouter(prefix="/identifications", tags=["掉签罐认批"])


@router.post("", status_code=201)
def open_case(body: IdentificationCaseInput, actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return identification.open_case(conn, body, actor["username"])


@router.get("/{identification_id}")
def get_case(identification_id: int, _actor=Depends(allow())):
    with transaction() as conn:
        return identification.detail(conn, identification_id)


@router.get("/by-can/{can_code}")
def trace(can_code: str, _actor=Depends(allow())):
    with transaction() as conn:
        return identification.trace_by_can(conn, can_code)


@router.post("/{identification_id}/drops", status_code=201)
def add_drop(identification_id: int, body: IdentificationDropInput,
             actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return identification.register_drop(conn, identification_id, body, actor["username"])


@router.post("/{identification_id}/confirmation", status_code=201)
def confirm(identification_id: int, body: IdentificationConfirmInput,
            actor=Depends(allow("admin"))):
    with transaction() as conn:
        return identification.confirm(conn, identification_id, body, actor["username"])
