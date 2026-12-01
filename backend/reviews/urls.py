from django.urls import path

from . import views

urlpatterns = [
    path("health", views.health),
    path("status", views.processing_status),
    path("import", views.import_reviews),
    path("export/labels.csv", views.export_labels),
    path("dashboard", views.dashboard),
    path("reviews", views.review_list),
    path("ask", views.ask),
]
