"""Smoke tests: the package is importable and packaging works.

These exist so `make check` has something real to run before the schemas land
(W0.2). They are deliberately trivial — they prove the toolchain, not behaviour.
"""

import sherlog


def test_package_imports() -> None:
    assert sherlog.__version__ == "0.1.0"
