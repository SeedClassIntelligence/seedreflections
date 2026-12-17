"""SeedFlow's 43 methodologies executed as code: no model, deterministic, source-traceable.

    from scia_runtime.seedflow.native import NativeSeedFlow
    result = NativeSeedFlow().run("inquiry")
    result.substance          # every element, link, reflexive check and receipt
    result.filtered           # hash-chained FilteredInquiry, same as the other modes
    result.brief()            # key findings for a downstream model or reader
"""
from scia_runtime.seedflow.native.engine import CLASSES, NativeResult, NativeSeedFlow
from scia_runtime.seedflow.native.substance import CONFIRMED, INFERRED, UNRESOLVED, Element, Substance

__all__ = ["CLASSES", "CONFIRMED", "INFERRED", "NativeResult", "NativeSeedFlow", "Element", "Substance", "UNRESOLVED"]
