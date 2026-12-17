import logging

from rest_framework.response import Response
from rest_framework.views import exception_handler as default_exception_handler


logger = logging.getLogger(__name__)


def wellness_ai_exception_handler(exc, context):
    response = default_exception_handler(exc, context)
    if response is not None:
        return response

    request = context.get('request')
    if request and request.path.startswith('/api/wellness-ai/'):
        logger.error(
            'Unhandled Wellness AI API exception',
            exc_info=(type(exc), exc, exc.__traceback__),
        )
        return Response(
            {'detail': 'The Wellness AI request could not be completed.'},
            status=500,
        )
    return None
