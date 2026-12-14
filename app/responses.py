"""
JSON responses, errors and request-body parsing shared by every API view.

All errors use the same shape:
    {"error": {"code": "validation_error", "message": "...", "fields": {"title": "..."}}}
"""
import json
from datetime import datetime, timezone as dt_timezone
from typing import Any, Dict, Optional

from django.conf import settings
from django.db.models import QuerySet
from django.http import HttpResponse, JsonResponse


class ApiError(Exception):
    """Raise anywhere inside an @api_view to answer with a JSON error."""

    def __init__(self, status: int, code: str, message: str,
                 fields: Optional[Dict[str, str]] = None, headers: Optional[Dict[str, str]] = None):
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.fields = fields
        self.headers = headers or {}

    def to_response(self) -> JsonResponse:
        body: Dict[str, Any] = {'code': self.code, 'message': self.message}
        if self.fields:
            body['fields'] = self.fields
        response = JsonResponse({'error': body}, status=self.status)
        for name, value in self.headers.items():
            response[name] = value
        return response


class ValidationError(ApiError):
    def __init__(self, fields: Dict[str, str], message: str = 'Invalid data.'):
        super().__init__(400, 'validation_error', message, fields=fields)


class NotFound(ApiError):
    def __init__(self, message: str = 'Not found.'):
        super().__init__(404, 'not_found', message)


class Forbidden(ApiError):
    def __init__(self, message: str = 'You do not have permission to do this.'):
        super().__init__(403, 'forbidden', message)


class NotAuthenticated(ApiError):
    def __init__(self, code: str = 'not_authenticated', message: str = 'Authentication required.'):
        super().__init__(401, code, message, headers={'WWW-Authenticate': 'Bearer'})


def ok(data: Any, status: int = 200) -> JsonResponse:
    return JsonResponse(data, status=status, safe=False)


def no_content() -> HttpResponse:
    return HttpResponse(status=204)


def format_datetime(value: Optional[datetime]) -> Optional[str]:
    """ISO 8601 in UTC with a Z suffix, as in the draft: 2026-11-09T15:00:00Z"""
    if value is None:
        return None
    return value.astimezone(dt_timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def parse_json_body(request) -> Dict[str, Any]:
    """Body of a JSON request as a dict. An empty body counts as {}."""
    if not request.body:
        return {}
    content_type = request.content_type or ''
    if content_type and content_type != 'application/json':
        raise ApiError(415, 'unsupported_media_type', 'The body must be JSON (Content-Type: application/json).')
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ApiError(400, 'invalid_json', 'The body is not valid JSON.')
    if not isinstance(data, dict):
        raise ApiError(400, 'invalid_json', 'The body must be a JSON object.')
    return data


def paginate(request, queryset: QuerySet) -> tuple[QuerySet, Dict[str, int]]:
    """Reads ?page= and ?page_size= and returns (page of the queryset, pagination info)."""
    default_size = settings.API_PAGE_SIZE
    max_size = settings.API_MAX_PAGE_SIZE
    errors: Dict[str, str] = {}

    def read_int(name: str, default: int, minimum: int, maximum: Optional[int] = None) -> int:
        raw = request.GET.get(name)
        if raw is None or raw == '':
            return default
        try:
            value = int(raw)
        except ValueError:
            errors[name] = 'Must be an integer.'
            return default
        if value < minimum or (maximum is not None and value > maximum):
            errors[name] = f'Must be between {minimum} and {maximum}.' if maximum else f'Must be at least {minimum}.'
        return value

    page = read_int('page', 1, 1)
    page_size = read_int('page_size', default_size, 1, max_size)
    if errors:
        raise ValidationError(errors, 'Invalid pagination parameters.')

    count = queryset.count()
    start = (page - 1) * page_size
    return queryset[start:start + page_size], {'count': count, 'page': page, 'page_size': page_size}
