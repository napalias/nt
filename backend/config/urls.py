from django.contrib import admin
from django.http import JsonResponse
from django.urls import path
from ninja import NinjaAPI

from apps.cadastre.api import router as cadastre_router
from apps.classifier.api import router as classifier_router
from apps.developers.api import router as developers_router
from apps.listings.activity_api import activity_router, live_router
from apps.listings.api import router as scrapes_router
from apps.listings.attention_api import router as attention_router
from apps.listings.sites_api import router as sites_router
from apps.listings.system_api import router as system_router
from apps.permits.api import router as permits_router
from apps.personal.api import router as personal_router
from apps.personal.export_api import router as export_router
from apps.personal.feed import router as feed_router
from apps.personal.keywords_api import router as keywords_router
from apps.personal.lan_api import router as lan_router
from apps.personal.market_api import router as market_router
from apps.planning.api import router as planning_router
from apps.search.api import router as search_router
from apps.search.digest_api import router as digest_router

api = NinjaAPI(title="Real Estate API", urls_namespace="api")
api.add_router("/", search_router)
api.add_router("/activity/", activity_router)
api.add_router("/attention/", attention_router)
api.add_router("/classifier/", classifier_router)
api.add_router("/developers/", developers_router)
api.add_router("/digest/", digest_router)
api.add_router("/export/", export_router)
api.add_router("/keywords/", keywords_router)
api.add_router("/lan/", lan_router)
api.add_router("/listings/", feed_router)
api.add_router("/live-browser/", live_router)
api.add_router("/market/", market_router)
api.add_router("/me/", personal_router)
api.add_router("/layers/", cadastre_router)
api.add_router("/permits/", permits_router)
api.add_router("/planning/", planning_router)
api.add_router("/scrapes/", scrapes_router)
api.add_router("/sites/", sites_router)
api.add_router("/system/", system_router)


def healthcheck(request) -> JsonResponse:
    return JsonResponse({"ok": True})


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/", api.urls),
    path("health/", healthcheck),
]
