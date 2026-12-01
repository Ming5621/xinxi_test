from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ..license_check import IdentityError, LicenseError, activate, is_loopback, status_for

router = APIRouter(prefix="/api/license", tags=["授权"])


class ActivateBody(BaseModel):
    serial: str = Field(min_length=1, max_length=100)
    device_name: str = Field(default="", max_length=100)


def _host(request: Request) -> str:
    client = request.client
    return client.host if client and client.host else ""


@router.get("/status")
def license_status(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return status_for(is_loopback(_host(request)))


@router.post("/activate")
def activate_license(body: ActivateBody, request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    if not is_loopback(_host(request)):
        raise HTTPException(status_code=403, detail="请在教师机本机浏览器中完成激活")
    try:
        return activate(body.serial, body.device_name)
    except IdentityError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LicenseError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.message) from exc
