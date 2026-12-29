from django.http import JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from .services import ApiError, plan_route


@require_GET
def health(request):
    return JsonResponse({"status": "ok"})


@require_GET
def route_api(request):
    start = (request.GET.get("start") or "").strip()
    finish = (request.GET.get("finish") or "").strip()
    if not start or not finish:
        return JsonResponse(
            {"error": "Query parameters 'start' and 'finish' are required, "
                      "e.g. /api/route/?start=Chicago,IL&finish=Dallas,TX"},
            status=400,
        )
    try:
        return JsonResponse(plan_route(start, finish))
    except ApiError as exc:
        return JsonResponse({"error": exc.message}, status=exc.status)


@require_GET
def index(request):
    return render(request, "routing/index.html")
