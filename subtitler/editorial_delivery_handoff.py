"""Bind a continuity repair to the delivery facts it actually considered."""
from copy import deepcopy
import hashlib
import json
from typing import Any

from subtitler.editorial_prefetch import selection_signature, vocal_scopes

KEY = "continuity_delivery_review"
EVIDENCE = "performance_expression_native_evidence"


def evidence_identity(packet: dict[str, Any]) -> str:
    material = dict(source_id=packet.get("source_id"), scope_ms=packet["scope_ms"],
                    observations=packet.get("vocal_observations", []),
                    native=packet.get(EVIDENCE, []))
    return hashlib.sha256(json.dumps(material, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def record(packet: dict[str, Any], plan: dict[str, Any], request: str) -> None:
    packet[KEY] = dict(role="delivery considered in coordinated continuity repair",
                       request=request, findings=deepcopy(packet.get("cross_owner_semantic_findings", [])),
                       decision=deepcopy(plan), evidence_identity=evidence_identity(packet),
                       selection=selection_signature(plan, packet.get("vocal_observations", [])))


def covers(packet: dict[str, Any], plan: dict[str, Any]) -> bool:
    reviewed = packet.get(KEY, {})
    if (not reviewed or reviewed.get("evidence_identity") != evidence_identity(packet)
            or reviewed.get("selection") != selection_signature(plan, packet.get("vocal_observations", []))):
        return False
    native = [e for e in packet.get(EVIDENCE, []) if e.get("status") != "unresolved"
              and e.get("observations") and e.get("binding", {}).get("source_id") == packet.get("source_id")]
    return all(any(e["binding"]["scope_ms"][0] <= lo and e["binding"]["scope_ms"][1] >= hi
                   for e in native) for lo, hi in vocal_scopes(packet))
