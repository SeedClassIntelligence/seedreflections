"""SeedFlow in front of the workspace chat route.

compile() is deterministic and depends only on (inquiry, depth), so the protocol text is
built once per depth and reused; each turn still gets its own package, digest and trace.
"""
from __future__ import annotations

import functools

from scia_runtime.seedflow.filter import CognitiveHandoffPackage, FilteredInquiry, SeedFlowFilter


@functools.lru_cache(maxsize=1)
def _filter() -> SeedFlowFilter:
    return SeedFlowFilter()


def seedflow_compile(inquiry: str, depth: str = "lean") -> FilteredInquiry:
    pkg = CognitiveHandoffPackage.build(inquiry, origin="workspace_chat")
    return _filter().compile(pkg, depth=depth)
