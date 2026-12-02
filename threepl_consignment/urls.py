from django.urls import include, path

from rest_framework.routers import SimpleRouter

from . import views
from .api import ThreePLViewSet

# One viewset of list-level actions, mounted at the API root, so the routes
# read /3pl-consignment/api/dashboard/ rather than …/api/3pl/dashboard/.
router = SimpleRouter()
router.register(r"", ThreePLViewSet, basename="api")

app_name = "threepl"

urlpatterns = [
    path("", views.home, name="home"),
    path("api/", include(router.urls)),
]
