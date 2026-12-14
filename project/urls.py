"""
URL configuration for project project.

The API lives under /api/v1/ (routes in app/urls.py).
https://docs.djangoproject.com/en/6.0/topics/http/urls/
"""
from django.conf import settings
from django.conf.urls.static import static
from django.http import JsonResponse
from django.urls import include, path

urlpatterns = [
    path('api/v1/', include('app.urls')),
]

if settings.DEBUG:
    # Uploaded photos. In production the web server (nginx, ...) must serve MEDIA_ROOT instead.
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)


# JSON instead of Django's HTML error pages (used when DEBUG is off)
def json_404(request, exception=None):
    return JsonResponse({'error': {'code': 'not_found', 'message': 'Not found.'}}, status=404)


def json_500(request):
    return JsonResponse({'error': {'code': 'server_error', 'message': 'Internal server error.'}}, status=500)


handler404 = json_404
handler500 = json_500
