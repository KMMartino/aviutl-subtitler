"""Check selected setup/outcome ownership without prescribing editorial taste."""
from typing import Any


def validate_unit_ledger(units: list[dict[str, Any]], sections: list[dict[str, Any]], evidence: list[dict[str, Any]]) -> None:
    refs = {r['id']: r for r in evidence}
    if not units or len({u['id'] for u in units}) != len(units):
        raise ValueError('Story units require unique identities')
    kept = [r for r in sections if r['treatment'] == 'keep']
    # Narrated ranges retain source visuals and their factual reference markers.
    # Replacing commentary is not equivalent to deleting the visual outcome.
    presented = [r for r in sections if r['treatment'] in {'keep', 'narrate'}]

    def retained(identity: str) -> bool:
        if identity not in refs:
            raise ValueError('Unknown story evidence')
        ref = refs[identity]
        ranges = kept if ref.get('kind') in {'exact_words', 'approximate_transcript'} else presented
        cursor = ref['start_ms']
        for row in sorted(ranges, key=lambda r: r['start_ms']):
            if row['end_ms'] <= cursor:
                continue
            if row['start_ms'] > cursor:
                return False
            cursor = row['end_ms']
            if cursor >= ref['end_ms']:
                return True
        return False

    def shown(identity: str) -> bool:
        ref = refs[identity]
        ranges = kept if ref.get('kind') in {'exact_words', 'approximate_transcript'} else presented
        return any(row['start_ms'] < ref['end_ms'] and ref['start_ms'] < row['end_ms'] for row in ranges)

    def validate_unit(unit: dict[str, Any]) -> None:
        setup, outcome = unit['setup_ids'], unit['outcome_ids']
        # One source artifact can show both the cause and its result (for example,
        # a dialogue line alongside the resulting game state). Roles are distinct;
        # their supporting artifacts need not be. Duplicate citations within a
        # role still add no evidence and indicate a malformed ledger.
        if not setup or len(set(setup)) != len(setup) or len(set(outcome)) != len(outcome):
            raise ValueError('Story unit needs setup evidence and unique citations within each role')
        state = unit['selection']
        setup_kept = [retained(i) for i in setup]
        outcome_kept = [retained(i) for i in outcome]
        if state == 'keep_setup_and_outcome':
            if not outcome or not all(setup_kept + outcome_kept):
                missing = [identity for identity, kept in zip(setup + outcome, setup_kept + outcome_kept) if not kept]
                raise ValueError(f'Retained setup loses its outcome; evidence not fully retained: {missing}; outcome required')
        elif state == 'omit_setup_and_outcome':
            if any(shown(i) for i in setup + outcome):
                raise ValueError('Whole-unit omission still shows its setup or outcome')
        elif state == 'outcome_only':
            if not outcome or any(shown(i) for i in setup) or not all(outcome_kept):
                raise ValueError('Outcome-only selection retains setup or loses outcome')
        elif state == 'narrated_meaning':
            # This claims factual meaning survives, never that source words survive.
            narrated = [r for r in sections if r['treatment'] == 'narrate']
            fact_ids = {identity for row in narrated for fact in row.get('facts', [])
                        for identity in fact['evidence_ids']}
            if not outcome or not all(i in fact_ids for i in setup + outcome):
                missing = sorted(set(setup + outcome) - fact_ids)
                raise ValueError(f'Narrated meaning needs explicit grounded facts for setup and outcome; missing fact citations: {missing}; outcome required')
            for identity in setup + outcome:
                ref = refs[identity]
                if not any(row['start_ms'] <= ref['start_ms'] and ref['end_ms'] <= row['end_ms'] for row in narrated):
                    raise ValueError('Narrated meaning borrows evidence outside its narration')
        elif state == 'unresolved_uncut':
            stamps = [refs[i] for i in setup + outcome]
            lo, hi = min(r['start_ms'] for r in stamps), max(r['end_ms'] for r in stamps)
            cursor = lo
            for row in sorted(kept, key=lambda r: r['start_ms']):
                if row['start_ms'] <= cursor:
                    cursor = max(cursor, row['end_ms'])
            if cursor < hi:
                raise ValueError('Unresolved unit is interrupted by an omission')
        else:
            raise ValueError('Unknown story-unit selection')

    failures = []
    for unit in units:
        try:
            validate_unit(unit)
        except ValueError as error:
            failures.append(f"{unit['id']}: {error}")
    if failures:
        raise ValueError('Story-unit ledger failures: ' + '; '.join(failures))
