"""Shared domain & HTTP exception types for WorkCurriculum."""

from __future__ import annotations


class AppError(Exception):
    """Base error carrying an HTTP status code."""

    status_code = 400


class ValidationError(AppError):
    status_code = 400


class AuthError(AppError):
    status_code = 401


class ForbiddenError(AppError):
    status_code = 403


class NotFoundError(AppError):
    status_code = 404


class ConflictError(AppError):
    status_code = 409


class UnsupportedMediaTypeError(AppError):
    status_code = 415


class RateLimitError(AppError):
    status_code = 429

    def __init__(self, message: str, retry_after: int = 60) -> None:
        super().__init__(message)
        self.retry_after = max(1, int(retry_after))


class ServiceUnavailableError(AppError):
    status_code = 503

