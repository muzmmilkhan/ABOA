import aboa_mcp_tasks


def test_package_importable() -> None:
    assert aboa_mcp_tasks.__version__ == "0.1.0"
