from functools import lru_cache

from aboa_common.settings import BaseServiceSettings


class ApiSettings(BaseServiceSettings):
    service_name: str = "aboa-api"
    api_prefix: str = "/api/v1"


@lru_cache
def get_settings() -> ApiSettings:
    return ApiSettings()
