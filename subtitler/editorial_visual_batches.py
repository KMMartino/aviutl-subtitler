"""Source-owned visual collection batches and exact observation projection."""
from copy import deepcopy
from typing import Any


def frame_schema(schema: dict[str, Any], frame_ids: list[str]) -> dict[str, Any]:
    if not frame_ids or len(frame_ids) > 20 or len(set(frame_ids)) != len(frame_ids):
        raise ValueError('Visual batches require one to twenty unique frame IDs')
    bound = deepcopy(schema)
    item = bound['properties']['observations']['items']
    del item['properties']['frame_id']
    item['required'].remove('frame_id')
    bound['properties']['observations'] = dict(type='object', additionalProperties=False,
        properties={identity: deepcopy(item) for identity in frame_ids}, required=frame_ids)
    return bound


def project_observations(result: dict[str, Any], frame_ids: list[str]) -> dict[str, Any]:
    values = result['observations']
    if not isinstance(values, dict) or set(values) != set(frame_ids):
        raise ValueError('Visual observations must cover their exact source-owned keys')
    return dict(result, observations=[dict(frame_id=identity, **values[identity]) for identity in frame_ids])
