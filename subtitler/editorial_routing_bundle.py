"""One source read for episode classification and its rich editorial route."""
from typing import Any

from .editorial_episode_roles import EPISODE_ROLE_POLICY, episode_role_schema, validate_episode_roles
from .editorial_segment_router import ROUTER_POLICY, route_schema, validate_route

BUNDLE_POLICY = (EPISODE_ROLE_POLICY + '\n' + ROUTER_POLICY.replace(
    'Explain consequential choices in existing reasons\nand episode_choices;',
    'Explain consequential choices in existing reasons;',
) + (
    '\nFirst identify the actual episode roles, then choose the passage route and '
    'broad treatment using those roles and source evidence. These are context and '
    'treatment decisions, not independent cuts. Preserve the full viewing contract '
    'and subepisode purposes. Apply the macro posture to each subepisode using its own evidence. '
    'Do not invent observations.\n'))


def bundle_schema(packet: dict[str, Any]) -> dict[str, Any]:
    return dict(type='object', properties=dict(
        roles=episode_role_schema(packet),
        route=route_schema([r['id'] for r in packet['evidence']], packet.get("fixed_passage", {}).get("kind"))),
        required=['roles', 'route'], additionalProperties=False)


def validate_bundle(value: dict[str, Any], packet: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    # A sampled image exactly at a half-open episode's end belongs to the next
    # episode. Remove only that redundant endpoint citation when other evidence
    # remains. Never reinterpret scope, remove foreign IDs or forgive empty proof.
    points = {b['id']: b['source_ms'] for b in packet['boundaries']}
    refs = {r['id']: r for r in packet['evidence']}
    episodes = []
    for episode in value['roles']['episodes']:
        finish = points[episode['end_id']]
        ids = [identity for identity in episode['evidence_ids'] if not (
            identity in refs and refs[identity]['kind'] == 'native_frame' and refs[identity]['start_ms'] == finish)]
        episodes.append(dict(episode, evidence_ids=ids or episode['evidence_ids']))
    roles = validate_episode_roles(dict(episodes=episodes), packet)
    route = value['route']
    validate_route(route, dict(packet, episode_roles=roles))
    return roles, route

