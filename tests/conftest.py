import os
from functools import partial

import pytest

os.environ.setdefault("SPARK_MASTER", "local[2]")
os.environ.setdefault("SPARK_SHUFFLE_PARTITIONS", "2")
os.environ.setdefault("SPARK_DRIVER_MEMORY", "2g")

import small_copy  # noqa: E402

from property_platform.config import local_settings  # noqa: E402


@pytest.fixture(scope="session")
def spark():
    from property_platform.spark import get_spark
    session = get_spark("property-platform-tests")
    yield session
    session.stop()


@pytest.fixture
def settings(tmp_path):
    return local_settings(tmp_path)


@pytest.fixture
def save_copy(tmp_path):
    """Writes a small downloaded copy: per source, {number: {column: value}}. Columns left out get an ordinary value."""
    return partial(small_copy.save_copy, tmp_path)
