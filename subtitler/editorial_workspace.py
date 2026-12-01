"""Verify reusable canonical artifacts before mutating a workspace."""
import hashlib
import json
from pathlib import Path
from typing import Any

from .editorial_test_pipeline import completed_prefix, STAGES

Json = dict[str, Any]
ARTIFACT_STAGES = {
    'source_evidence': ('audio/result.json', 'audio/native.wav', 'audio/planner-evidence.json',
                        'visual/combined.json', 'features/prepass.json'),
    'integrated_collection': ('features/combined.json',),
    'source_thoughts': ('meaning/validated.json',),
    'shared_structure': ('structure/validated.json',),
    'macro_culling': ('macro-culling/validated.json',),
    'semantic_handoffs': ('semantic-handoffs/complete.json',),
    'global_integrity': ('global-integrity.json',),
    'export': ('summary.json',),
}
TIMELINE = 'structure/fixed-passages/encounter-timelines/validated.json'


def compatible_timeline(root: Path, structure: Json, source: str, *, bindings: dict[str, str] | None = None) -> bool:
    from .editorial_encounter_ownership import retry_parents
    parents = [p for unit in structure['units'] for p in retry_parents(unit)]
    if not parents:
        return True
    if not (root/TIMELINE).is_file():
        return False
    if bindings is not None and bindings.get(TIMELINE) != file_binding(root/TIMELINE):
        return False
    try:
        timeline = read(root/TIMELINE)
    except (UnicodeError, json.JSONDecodeError):
        return False
    if not isinstance(timeline, dict) or not isinstance(timeline.get('spans'), list):
        return False
    ids = {row.get('id') for row in timeline['spans'] if isinstance(row, dict)
           and isinstance(row.get('attempts'), list) and isinstance(row.get('intervals'), list)}
    return (timeline.get('source_id') == source and timeline.get('interval_version') == 2
            and all(p.get('id') and p['id'] in ids for p in parents))


MUTABLE_AT = {
    'audio/planner-evidence.json': {'source_thoughts'},
    'features/combined.json': {'requested_context', 'performance_context', 'semantic_handoffs', 'narration_consolidation'},
    'semantic-handoffs/complete.json': {'narration_consolidation'},
}
OWNER_WRITERS = {'requested_context', 'performance_context', 'semantic_handoffs', 'narration_consolidation'}


def read(path: Path) -> Json:
    return json.loads(path.read_text(encoding='utf8'))


def file_binding(path: Path) -> str:
    if path.suffix != '.json':
        stat = path.stat()
        return f'{stat.st_size}:{stat.st_mtime_ns}'
    return hashlib.sha256(path.read_bytes()).hexdigest()


def planning_units(root: Path) -> list[Json]:
    from .editorial_planning_roster import ROSTER
    path = root/ROSTER
    return read(path if path.exists() else root/'structure/validated.json')['units']


def owner_files(root: Path, source_id: str, *, verify_pairs: bool = True) -> list[str]:
    units = planning_units(root)
    expected = {f'{i:03}' for i in range(len(units))}
    for filename in ('packet.json', 'validated.json'):
        actual = {path.parent.name for path in root.glob(f'local/*/{filename}')}
        if actual != expected:
            raise ValueError(f'Local planning {filename} roster differs from structure '
                             f'(missing {sorted(expected-actual)}, extra {sorted(actual-expected)})')
    paths: list[str] = []
    for i, unit in enumerate(units):
        folder = f'local/{i:03}'
        packet_name, plan_name = f'{folder}/packet.json', f'{folder}/validated.json'
        if verify_pairs:
            packet, plan = (read(root/name) for name in (packet_name, plan_name))
            scope = [unit['start_ms'], unit['end_ms']]
            sections = plan['sections']
            if (packet['source_id'] != source_id or plan['source_id'] != source_id or packet['scope_ms'] != scope
                    or not sections or [sections[0]['start_ms'], sections[-1]['end_ms']] != scope
                    or any(a['end_ms'] != b['start_ms'] for a, b in zip(sections, sections[1:]))):
                raise ValueError(f'Local planning owner {i} has inconsistent source or scope')
        paths.extend((packet_name, plan_name))
    return paths


def artifact_names(root: Path, prefix: Json, source_id: str) -> list[str]:
    names = [name for stage, paths in ARTIFACT_STAGES.items() if stage in prefix for name in paths]
    if 'source_evidence' in prefix:
        for optional in ('recording-overlays/plan.json', 'audio/voice-recovery.json'):
            if (root/optional).is_file():
                names.append(optional)
        names.extend(path.relative_to(root).as_posix() for path in sorted((root/'audio').glob('alignment-vad-*.json')))
    if 'shared_structure' in prefix and (root/TIMELINE).is_file():
        names.append(TIMELINE)
    if 'local_planning' in prefix:
        from .editorial_planning_roster import ROSTER
        if (root/ROSTER).exists():
            names.append(ROSTER.as_posix())
        names.extend(owner_files(root, source_id))
    return names


def capture(root: Path, records: Json, source_id: str) -> dict[str, str]:
    return {name: file_binding(root/name) for name in artifact_names(root, completed_prefix(records), source_id)}


def validate(root: Path, checkpoint: Json, source_id: str, *, regenerate_timeline: bool = False) -> None:
    if checkpoint.get('source_id') != source_id:
        raise ValueError('Stored pipeline state belongs to a different source')
    records = checkpoint['stages']
    prefix = completed_prefix(records)
    paused = STAGES[len(prefix)] if len(prefix) < len(STAGES) else ''
    interrupted = paused if records.get(paused, {}).get('status') in {'running', 'blocked', 'paused_provider'} else ''
    bindings = checkpoint.get('artifact_bindings', {})
    if prefix and not bindings:
        raise ValueError('Checkpoint lacks artifact bindings; use a fresh workspace')
    if interrupted == 'semantic_handoffs':
        verify_semantic_generation(root)
    required = set(artifact_names(root, prefix, source_id))
    for name in sorted(required | set(bindings or {})):
        if name == TIMELINE and (regenerate_timeline or name not in bindings):
            continue  # Historical seeds did not bind the timeline; import regenerates structure.
        path = root/name
        if not path.is_file():
            raise ValueError(f'Completed checkpoint is missing {name}')
        if interrupted in MUTABLE_AT.get(name, set()) or (name.startswith('local/') and interrupted in OWNER_WRITERS):
            # These stages may publish legitimate owner updates before returning.
            # The active semantic repair journal verifies exact owner generations.
            continue
        if file_binding(path) != bindings.get(name):
            raise ValueError(f'Completed checkpoint has changed artifact {name}')


def verify_semantic_generation(root: Path) -> None:
    from .editorial_repair_journal import bind, owner_pair, RepairRound
    target = root/'semantic-handoffs'
    path = target/'resume-state.json'
    if not path.exists():
        return  # Initial deterministic boundary placement can still be in progress.
    state = read(path)
    if state['phase'] in ('repairing', 'fading'):
        journal = (target/state['repair_journal']).resolve(strict=True)
        if not journal.is_relative_to(target.resolve()):
            raise ValueError('Semantic repair journal escaped its review workspace')
        RepairRound(root, journal).verify()
        return
    expected = state.get('owner_bindings')
    if expected is not None:
        for index, identity in expected.items():
            if bind(owner_pair(root, int(index))) != identity:
                raise ValueError(f'Semantic audit owner {index} changed outside the recorded generation')
