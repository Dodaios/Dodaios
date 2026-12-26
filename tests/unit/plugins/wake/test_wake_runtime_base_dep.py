"""Check the provider as discovered by the runtime protocol."""

from dodaios.core.protocols import WakeWordProvider
from dodaios.plugins.wake.dodaios_provider import DodaiosWakeProvider


def test_base_provider_is_lazy_and_speaks_the_shared_protocol() -> None:
    provider = DodaiosWakeProvider()
    assert isinstance(provider, WakeWordProvider)
    assert provider.name == "dodaios"
    assert provider.supported_keywords == ("Dodaios",)
    assert provider._model is None
