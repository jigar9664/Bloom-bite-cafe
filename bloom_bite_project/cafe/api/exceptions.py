from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.views import exception_handler


def custom_exception_handler(exc, context):
    """Return consistent JSON error envelopes for all DRF API exceptions."""
    response = exception_handler(exc, context)
    if response is None:
        return None

    code = "api_error"
    if isinstance(exc, APIException):
        detail = exc.get_codes()
        if isinstance(detail, str):
            code = detail
        elif isinstance(detail, dict) and detail:
            code = "validation_error"

    message = "Request could not be processed."
    if isinstance(response.data, dict) and "detail" in response.data:
        message = str(response.data["detail"])
    elif response.status_code == status.HTTP_400_BAD_REQUEST:
        message = "Invalid request data."

    response.data = {
        "error": {
            "code": code,
            "status": response.status_code,
            "message": message,
            "details": response.data,
        }
    }
    return response
