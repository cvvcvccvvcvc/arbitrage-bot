"""The default deployable image cannot bypass the complete test stage."""

from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_default_runtime_image_depends_on_complete_suite_without_shipping_tests():
    dockerfile = (ROOT / "Dockerfile").read_text()
    base, separator, remainder = dockerfile.partition("FROM runtime-base AS test")
    assert separator
    test_stage, separator, runtime_stage = remainder.partition("FROM runtime-base AS runtime")
    assert separator
    assert "COPY main.py ./" in base
    assert "COPY tests ./tests" in test_stage
    assert "COPY scripts ./scripts" in test_stage
    assert "RUN pytest tests/" in test_stage
    assert "COPY --from=test /tmp/arbitrage-tests-passed /opt/arbitrage/tests-passed" in runtime_stage
    assert "COPY tests" not in runtime_stage
    assert "pytest" not in runtime_stage

    ignored = set((ROOT / ".dockerignore").read_text().splitlines())
    assert ".env" in ignored and ".env.*" in ignored
    assert "tests" not in ignored
    assert "scripts" not in ignored
