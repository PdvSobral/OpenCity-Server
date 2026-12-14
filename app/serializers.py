"""
Conversion of models to the JSON shapes of the API (written by hand, no framework).
The report shape follows the example in docs/Draft_Arquitetura_API.pdf.
"""
from typing import Any, Dict, Optional

from django.http import HttpRequest

from app.models import (AppUser, AuthSession, Report, ReportCategory, ReportComment, ReportPhoto,
                        ReportStatusHistory)
from app.responses import format_datetime


def session_to_dict(session: AuthSession, primary: Optional[str], secondary: str) -> Dict[str, Any]:
    """Tokens of a session. primary is None on refresh (the client keeps the one it has)."""
    data = {
        'token_type': 'Bearer',
        'anonymous': session.is_anonymous,
        'secondary_token': secondary,
        'secondary_expires_at': format_datetime(session.secondary_expires_at),
        'user': None if session.is_anonymous else user_to_dict(session.user),
    }
    if primary is not None:
        data['primary_token'] = primary
        data['primary_expires_at'] = format_datetime(session.primary_expires_at)
    return data


def user_to_dict(user: AppUser) -> Dict[str, Any]:
    return {
        'id': str(user.id),
        'username': user.username,
        'display_name': user.display_name,
        'account_type': user.account_type.name,
        'is_admin': user.is_admin,
    }


def category_to_dict(category: ReportCategory) -> Dict[str, Any]:
    return {
        'id': category.id,
        'name': category.name,
        'description': category.description,
    }


def report_to_dict(report: Report) -> Dict[str, Any]:
    data = {
        'id': str(report.id),
        'author_id': str(report.creator_id),
        'title': report.title,
        'description': report.description,
        'category_id': report.category_id,
        'latitude': report.latitude,
        'longitude': report.longitude,
        'address': report.address,
        'severity': report.severity,
        'status': report.status.name if report.status_id else None,
        'created_at': format_datetime(report.created_at),
        'updated_at': format_datetime(report.updated_at),
    }
    # Extra values, present when the query annotated them (see views._report_queryset)
    if hasattr(report, 'vote_count'):
        data['vote_count'] = report.vote_count
    if hasattr(report, 'has_voted'):
        data['has_voted'] = report.has_voted
    return data


def photo_to_dict(photo: ReportPhoto, request: Optional[HttpRequest] = None) -> Dict[str, Any]:
    url = photo.file.url
    return {
        'id': str(photo.id),
        'report_id': str(photo.report_id),
        'url': request.build_absolute_uri(url) if request is not None else url,
        'content_type': photo.content_type,
        'created_at': format_datetime(photo.created_at),
    }


def comment_to_dict(comment: ReportComment, hide_author: bool = False) -> Dict[str, Any]:
    """hide_author: anonymous clients do not see who wrote the comment."""
    return {
        'id': str(comment.id),
        'report_id': str(comment.report_id),
        'author_id': None if hide_author else str(comment.comment_user_id),
        'author_display_name': None if hide_author else comment.comment_user.display_name,
        'content': comment.content,
        'reply_to_id': str(comment.reply_to_id) if comment.reply_to_id else None,
        'created_at': format_datetime(comment.created_at),
    }


def history_to_dict(entry: ReportStatusHistory) -> Dict[str, Any]:
    return {
        'id': entry.id,
        'report_id': str(entry.report_id),
        'status': entry.new_status.name,
        'changed_by_id': str(entry.changed_by_id),
        'changed_at': format_datetime(entry.changed_at),
    }
