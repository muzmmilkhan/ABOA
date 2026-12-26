import aboa_api


def test_package_importable() -> None:
    assert aboa_api.__version__ == "0.1.0"
