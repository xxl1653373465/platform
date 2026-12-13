from __future__ import annotations
from fastapi import Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    def __init__(self, code: str, message: str, status: int = 400, detail=None, retryable: bool = False):
        self.code = code
        self.message = message
        self.status = status
        self.detail = detail
        self.retryable = retryable
        super().__init__(message)

    def body(self):
        return {"error": {"code": self.code, "message": self.message,
                          "detail": self.detail, "retryable": self.retryable}}


ERRORS = {
    "SERVICE_UNAVAILABLE": (503, True),
    "SERVICE_NOT_IMPLEMENTED": (501, False),
    "MODEL_MISSING": (409, False),
    "TRAINING_SAMPLE_INSUFFICIENT": (422, False),
    "TRAINING_PARAM_INVALID": (400, False),
    "INFERENCE_FAILED": (500, True),
    "WATERTIGHT_FREE_EDGE": (422, True),
    "MESH_QUALITY_GATE": (422, True),
    "MCP_NOT_PUBLISHED": (409, False),
    "PERMISSION_DENIED": (403, False),
    "SCOPE_FORBIDDEN": (403, False),
    "TASK_STATE_INVALID": (409, False),
    "VECTOR_INGEST_FAILED": (500, True),
    "NOT_FOUND": (404, False),
    "RETRY_EXHAUSTED": (409, False),
    "DUPLICATE_FOUND": (409, False),
    "TRANSFER_SAME_MODULE": (409, False),
    "TRANSFER_NOT_PENDING": (409, False),
    "TRANSFER_ALREADY_PENDING": (409, False),
    "VALIDATION_ERROR": (400, False),
    "LLM_UNAVAILABLE": (503, True),
}


def err(code: str, message: str, detail=None) -> ApiError:
    status, retryable = ERRORS.get(code, (400, False))
    return ApiError(code, message, status, detail, retryable)


async def api_error_handler(request: Request, exc: ApiError):
    return JSONResponse(exc.body(), status_code=exc.status)


async def generic_error_handler(request: Request, exc: Exception):
    from .db import log
    log("error", "api", f"{type(exc).__name__}: {exc}")
    return JSONResponse({"error": {"code": "INTERNAL_ERROR", "message": str(exc) or type(exc).__name__,
                                   "detail": None, "retryable": True}}, status_code=500)
