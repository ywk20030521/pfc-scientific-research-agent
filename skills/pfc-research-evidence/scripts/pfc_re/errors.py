"""统一错误码与异常。所有接口返回机器可读错误，不用自然语言作为唯一交换格式。"""

from enum import Enum
from typing import Any, Dict


class ErrorCode(str, Enum):
    SCHEMA_VALIDATION_ERROR = "SCHEMA_VALIDATION_ERROR"
    INVALID_REFERENCE = "INVALID_REFERENCE"
    INVALID_TRANSITION = "INVALID_TRANSITION"
    DUPLICATE_ID = "DUPLICATE_ID"
    VERSION_CONFLICT = "VERSION_CONFLICT"
    NOT_FOUND = "NOT_FOUND"
    UNSUPPORTED_SCHEMA_VERSION = "UNSUPPORTED_SCHEMA_VERSION"
    MIGRATION_REQUIRED = "MIGRATION_REQUIRED"
    MIGRATION_FAILED = "MIGRATION_FAILED"
    HASH_MISMATCH = "HASH_MISMATCH"
    IDEMPOTENCY_CONFLICT = "IDEMPOTENCY_CONFLICT"
    FAKE_PASS = "FAKE_PASS"


class ContractError(Exception):
    def __init__(
        self,
        code: ErrorCode,
        message: str,
        details: Dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    def to_dict(self) -> Dict[str, Any]:
        return {
            "ok": False,
            "error_code": self.code.value,
            "message": self.message,
            "details": self.details,
        }
