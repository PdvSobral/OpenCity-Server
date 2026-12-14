"""API v1 routes (served under /api/v1/, see project/urls.py)."""
from django.urls import path

from app import views


def route(pattern: str, view, name: str) -> list:
    """The same route with and without the trailing slash: /reports and /reports/ both work."""
    return [path(pattern, view, name=name), path(f'{pattern}/', view)]


urlpatterns = [
    # Never encrypted (bootstrap)
    *route('server-info', views.server_info, 'server-info'),
    *route('public-key', views.public_key, 'public-key'),

    # Sessions (the client sends its RSA public key in the body)
    *route('auth/register', views.register, 'auth-register'),
    *route('auth/login', views.login, 'auth-login'),
    *route('auth/anonymous', views.anonymous, 'auth-anonymous'),
    *route('auth/refresh', views.refresh, 'auth-refresh'),  # Bearer <primary token>
    *route('auth/logout', views.logout, 'auth-logout'),

    # Anonymous or account (read-only)
    *route('categories', views.categories, 'categories'),
    *route('reports', views.reports, 'reports'),  # GET anonymous, POST account
    *route('reports/<uuid:report_id>', views.report_detail, 'report-detail'),
    *route('reports/<uuid:report_id>/comments', views.report_comments, 'report-comments'),  # GET anonymous, POST account
    *route('reports/<uuid:report_id>/history', views.report_history, 'report-history'),

    # Account
    *route('me', views.me, 'me'),
    *route('reports/<uuid:report_id>/vote', views.report_vote, 'report-vote'),

    # Authenticated - author of the report
    *route('reports/<uuid:report_id>/photos', views.report_photos, 'report-photos'),

    # Authenticated - administrator
    *route('reports/<uuid:report_id>/status', views.report_status, 'report-status'),
]
