import aboa_policy


def test_package_importable() -> None:
    assert aboa_policy.__version__ == "0.1.0"
