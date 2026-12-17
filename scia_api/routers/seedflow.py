"""SeedFlow pre-model filter routes (`/api/v2/seedflow/*`).

Read the codified 43-methodology registry and compile an inquiry through the three filter
layers into model-ready messages. No model is called here: the filter is model-agnostic and
its output can be handed to whichever model the workspace routes to.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from scia_api.deps import SessionContext, require_authenticated
from scia_runtime.seedflow import CognitiveHandoffPackage, SeedFlowFilter, StageFrame, load_registry

router = APIRouter(prefix="/api/v2/seedflow", tags=["seedflow"])


class CompileBody(BaseModel):
    inquiry: str = Field(..., min_length=1, max_length=24000)
    locked_intent: str = Field(default="", max_length=6000)
    constraints: list[str] = Field(default_factory=list, max_length=50)
    context: dict[str, str] = Field(default_factory=dict)
    depth: str = Field(default="lean", pattern="^(lean|standard|full)$")


@router.get("/layers")
def get_layers(session: SessionContext = Depends(require_authenticated)) -> dict[str, Any]:
    reg = load_registry()
    return {
        "name": reg.data["name"], "kind": reg.data["kind"], "description": reg.data["description"],
        "layers": [{"number": p.number, "name": p.name, "responsibility": p.responsibility,
                    "methodologies": [m.summary() for m in p.methodologies]} for p in reg.phases],
    }


@router.get("/methodologies/{ref}")
def get_methodology(ref: str, session: SessionContext = Depends(require_authenticated)) -> dict[str, Any]:
    try:
        m = load_registry().get(ref)
    except KeyError:
        raise HTTPException(status_code=404, detail="Unknown SeedFlow methodology")
    return {**m.raw, "frame": StageFrame(m).render("full")}


class NativeBody(BaseModel):
    inquiry: str = Field(..., min_length=1, max_length=24000)
    locked_intent: str = Field(default="", max_length=6000)


@router.post("/native")
def native_filter(body: NativeBody, session: SessionContext = Depends(require_authenticated)) -> dict[str, Any]:
    """Run the 43 methodologies as code (no model) and return every finding, check and receipt."""
    from scia_runtime.seedflow.native import NativeSeedFlow

    pkg = CognitiveHandoffPackage.build(body.inquiry, locked_intent=body.locked_intent, origin="api")
    return NativeSeedFlow(load_registry()).run(pkg).to_dict()


@router.post("/executive")
def executive_filter(body: NativeBody, session: SessionContext = Depends(require_authenticated)) -> dict[str, Any]:
    """The SeedFlow Executive Engine: CognitiveFrame, StrategicFrame and ValidatedFrame for the inquiry (no model)."""
    from scia_runtime.seedflow.executive import ExecutiveEngine

    pkg = CognitiveHandoffPackage.build(body.inquiry, locked_intent=body.locked_intent, origin="api")
    return ExecutiveEngine(load_registry()).run(pkg).to_dict()


@router.post("/compile")
def compile_inquiry(body: CompileBody, session: SessionContext = Depends(require_authenticated)) -> dict[str, Any]:
    pkg = CognitiveHandoffPackage.build(body.inquiry, locked_intent=body.locked_intent,
                                        constraints=body.constraints, context=body.context, origin="api")
    out = SeedFlowFilter().compile(pkg, depth=body.depth).to_dict()
    for r in out["records"]:  # the per-stage frames are already in the protocol message
        r.pop("output", None)
    return out
