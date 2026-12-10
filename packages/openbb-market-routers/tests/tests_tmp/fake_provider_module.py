"""Synthetic provider module with on-disk source (RegistryMap inspects getfile)."""

from typing import Any

from openbb_core.provider.abstract.data import Data
from openbb_core.provider.abstract.fetcher import Fetcher
from openbb_core.provider.abstract.query_params import QueryParams


class FakeQueryParams(QueryParams):
    pass


class FakeData(Data):
    pass


class FakeFetcher(Fetcher[FakeQueryParams, list[FakeData]]):
    @staticmethod
    def transform_query(params: dict[str, Any]) -> FakeQueryParams:
        return FakeQueryParams(**params)

    @staticmethod
    async def aextract_data(query: FakeQueryParams, credentials: dict[str, str] | None) -> Any:
        raise NotImplementedError

    @staticmethod
    def transform_data(query: FakeQueryParams, data: Any, **kwargs) -> list[FakeData]:
        raise NotImplementedError
