from django.http import HttpResponseBadRequest, JsonResponse

from .ingestion import MAX_BYTES


class ImportSizeMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        route = request.resolver_match.url_name
        if request.method != "POST" or route not in ("imports", "api-imports"):
            return None

        length = request.META.get("CONTENT_LENGTH", "")
        if length.isascii() and length.isdecimal() and (len(length) > 9 or int(length) > MAX_BYTES + 65_536):
            message = "CSV exceeds the 2 MiB limit."
            if route == "api-imports":
                return JsonResponse({"errors": {"file": [{"message": message, "code": ""}]}}, status=400)
            return HttpResponseBadRequest(message, content_type="text/plain; charset=utf-8")
        return None
