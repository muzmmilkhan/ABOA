import aboa_ingestion


def test_package_importable() -> None:
    assert aboa_ingestion.__version__ == "0.1.0"
