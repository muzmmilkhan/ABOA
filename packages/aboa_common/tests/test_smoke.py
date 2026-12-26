import aboa_common


def test_package_importable() -> None:
    assert aboa_common.__version__ == "0.1.0"
