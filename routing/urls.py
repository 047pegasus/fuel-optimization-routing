from django.urls import path
from .views import FuelStationListView, RouteCalculateView, RouteHistoryView, LocationSuggestView

urlpatterns = [
    path('stations/', FuelStationListView.as_view(), name='fuel-stations'),
    path('stations', FuelStationListView.as_view()),
    path('route/calculate/', RouteCalculateView.as_view(), name='route-calculate'),
    path('route/calculate', RouteCalculateView.as_view()),
    path('route/history/', RouteHistoryView.as_view(), name='route-history'),
    path('route/history', RouteHistoryView.as_view()),
    path('location/suggest/', LocationSuggestView.as_view(), name='location-suggest'),
    path('location/suggest', LocationSuggestView.as_view()),
]