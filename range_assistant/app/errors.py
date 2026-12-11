"""Errors the UI can show as plain sentences."""


class AppError(Exception):
    pass


class BadInput(AppError):
    pass


class NotFound(AppError):
    pass


class Conflict(AppError):
    pass
