"""
generator/api/exceptions.py
Typed exception hierarchy for the API layer.

Each exception maps to a specific HTTP status code in the route exception
handlers registered on app.py. Raising a typed exception from the service
layer (or a route) guarantees the correct status code without leaking
implementation details into error responses.

HTTP mapping summary:
  GenerationTimeoutError  → 504 Gateway Timeout
  GroqUnavailableError    → 503 Service Unavailable
  GenerationNotFoundError → 404 Not Found
  AuthenticationError     → 401 Unauthorized
  RateLimitError          → 429 Too Many Requests
  RequestBodyTooLargeError → 413 Content Too Large
  (Pydantic ValidationError → 422, handled by FastAPI default)
  (JSON parse errors       → 400, handled by FastAPI default)
  (unhandled Exception     → 500, handled by catch-all handler)
"""

from __future__ import annotations


class GeneratorAPIError(Exception):
    """Base for all typed API-layer exceptions."""

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class GenerationTimeoutError(GeneratorAPIError):
    """
    Raised when the 90-second wall-clock timeout on the LLM generation call
    is exceeded.  Maps to HTTP 504 Gateway Timeout.
    """


class GroqUnavailableError(GeneratorAPIError):
    """
    Raised when the Groq API itself returns an error or is unreachable
    (distinct from a local timeout).  Maps to HTTP 503 Service Unavailable.
    """


class GenerationNotFoundError(GeneratorAPIError):
    """
    Raised when a log_id does not exist or its generated_file is missing
    from disk.  Maps to HTTP 404 Not Found.
    """


class AuthenticationError(GeneratorAPIError):
    """
    Raised when the X-API-Key header is missing or does not match the
    value of the GENERATOR_API_KEY environment variable.
    Maps to HTTP 401 Unauthorized.
    """


class RateLimitError(GeneratorAPIError):
    """
    Raised (or mapped from slowapi's RateLimitExceeded) when an API key
    exceeds the configured request rate.  Maps to HTTP 429 Too Many Requests.
    """


class RequestBodyTooLargeError(GeneratorAPIError):
    """
    Raised by the body-size ASGI middleware when the incoming request body
    exceeds the configured maximum.  Maps to HTTP 413 Content Too Large.
    """
