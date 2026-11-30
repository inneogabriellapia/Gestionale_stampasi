from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path, re_path

from web.sicurezza import AccessoSicuro, documento

urlpatterns = [
    path("amministrazione/", admin.site.urls),
    path("accedi/", AccessoSicuro.as_view(), name="login"),
    path("esci/", auth_views.LogoutView.as_view(), name="logout"),
    # I documenti archiviati (fatture, visual) sono visibili solo agli utenti autenticati
    re_path(r"^media/(?P<path>.+)$", documento, name="documento"),
    path("", include("web.urls")),
]
