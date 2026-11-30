from tempfile import TemporaryDirectory

from bleepling.services.performance_service import performance_sample


_cache = TemporaryDirectory(prefix="bleepling-test-sprache-")


def speech_sample():
    return performance_sample(_cache.name)
