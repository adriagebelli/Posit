import time
from typing import Callable, TypeVar

from google.genai.errors import APIError

T = TypeVar("T")

_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
_MAX_ATTEMPTS = 3


def generate_content_with_retry(generate: Callable[[], T]) -> T:
    for attempt in range(_MAX_ATTEMPTS):
        try:
            return generate()
        except APIError as error:
            if error.code not in _RETRYABLE_STATUS_CODES or attempt == _MAX_ATTEMPTS - 1:
                raise

            delay = 2 ** attempt
            print(f"Gemini ha retornat un error temporal ({error.code}); nou intent en {delay}s.")
            time.sleep(delay)
