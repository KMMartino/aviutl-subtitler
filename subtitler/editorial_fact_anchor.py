"""Select factual reference images without certifying an entire narration claim."""
from typing import Any


def candidates(fact: dict[str, Any], section: dict[str, Any], frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    lookup = {f['id']: f for f in frames}
    anchor = lookup.get(fact['anchor_frame_id'])
    if anchor is None:
        return []
    nearby = [f for f in frames if section['start_ms'] <= f['source_ms'] < section['end_ms']
              and abs(f['source_ms']-anchor['source_ms']) <= 8000]
    selected = sorted(nearby, key=lambda f: (abs(f['source_ms']-anchor['source_ms']), f['source_ms']))[:8]
    return sorted(selected, key=lambda f: f['source_ms'])


def anchor_question(frames: list[dict[str, Any]]) -> dict[str, Any]:
    return dict(type='choice', name='anchor', instructions=
        'Choose the original image that best visually illustrates the supplied factual marker. '
        'Match the actual subject/screen/event rather than trusting a timestamp or prior observation. '
        'A fact describing a multi-frame change may use one representative stage; this choice does '
        'NOT certify every numeric/textual assertion. Prefer the supplied original anchor when it '
        'already illustrates the subject. If none shows the relevant subject, choose unknown.',
        choices=[dict(value=f['id'], description=f'Image {i+1}; original source time {f["source_ms"]}ms')
                 for i, f in enumerate(frames)] + [dict(value='unknown', description='No suitable reference image.')])


def selected_anchor(result: dict[str, Any], frames: list[dict[str, Any]]) -> str | None:
    answers = result['answers']
    if len(answers) != 1 or answers[0].get('name') != 'anchor':
        raise ValueError('Fact anchor answer ownership mismatch')
    answer = answers[0]
    if answer['type'] != 'choice' or answer['confidence'] < .9 or answer['choice'] == 'unknown':
        return None
    if answer['choice'] not in {f['id'] for f in frames}:
        raise ValueError('Fact anchor references an unsupplied image')
    return str(answer['choice'])
