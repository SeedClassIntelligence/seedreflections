"""SeedFlow: the model-agnostic, pre-model cognitive filter (3 layers, 43 methodologies).

    from scia_runtime.seedflow import SeedFlowFilter, CognitiveHandoffPackage
    filtered = SeedFlowFilter().compile("inquiry")          # no model involved
    filtered = SeedFlowFilter().run("inquiry", examiner)     # examiner: any str -> str callable
    messages = filtered.to_messages()                        # hand to any chat model
"""
from scia_runtime.seedflow.filter import (
    CognitiveHandoffPackage,
    Examiner,
    FilteredInquiry,
    SeedFlowFilter,
    StageFrame,
    StageRecord,
    filter_inquiry,
)
from scia_runtime.seedflow.registry import Methodology, Phase, Registry, load_registry

__all__ = [
    "CognitiveHandoffPackage", "Examiner", "FilteredInquiry", "Methodology", "Phase", "Registry",
    "SeedFlowFilter", "StageFrame", "StageRecord", "filter_inquiry", "load_registry",
]
