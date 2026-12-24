import pytest


@pytest.fixture(autouse=True)
def _clean_panel_cache():
    """Кэш панели общий на процесс: данные одного теста не должны доставаться другому."""
    from bot.pcache import CACHE
    for d in (CACHE._data, CACHE._inflight, CACHE._gen, CACHE._warmed):
        d.clear()
    yield
