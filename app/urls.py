from django.urls import path
from . import views
from os import environ as dotenv
from app.views import report_list_api, report_detail_api, marker_list_api

urlpatterns = [
    # Like this, it will send a redirect, so all images are in the same place.
    # path('favicon.ico', RedirectView.as_view(url=static('assets/favicon.ico'))),
    path('status/', views.api_base, name='api_base'),
    path('auth/', views.authenticate_api, name='api_auth'),

    path('reports/', report_list_api, name='api_reports_list'),
    path('reports/<int:report_id>', report_detail_api, name='api_report_detail'),
    path('markers/', marker_list_api, name='api_markers_list'),
]

if dotenv.get("RSA_LAYER", "False") == "True":
    urlpatterns.append(path('public-key/', views.get_public_key, name='api_public_key'))
