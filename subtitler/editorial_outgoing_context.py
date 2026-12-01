"""Expose measurable microphone-quiet tails without declaring gameplay worthless."""
from typing import Any


def outgoing_quiet_context(plan: dict[str, Any], packet: dict[str, Any]) -> list[dict[str, Any]]:
    windows = []
    for left, right in zip(plan['sections'], plan['sections'][1:]):
        if left['treatment'] != 'keep' or right['treatment'] == 'keep':
            continue
        a, b = left['start_ms'], left['end_ms']
        ends = [min(b,v['end_ms']) for v in packet['protected_audio'] if v['start_ms'] < b and v['end_ms'] > a]
        start = max([a,*ends])
        if b-start < 1000:
            continue
        windows.append(dict(start_ms=start,end_ms=b,mic_voice_quiet_ms=b-start,
            outgoing_start_id=left['start_id'],outgoing_end_id=left['end_id'],
            frame_ids=[f['id'] for f in packet['frames'] if start<=f['source_ms']<b],
            authority='measured microphone inactivity; not game silence or an automatic removal'))
    return windows


def incoming_quiet_context(plan: dict[str, Any], packet: dict[str, Any]) -> list[dict[str, Any]]:
    """Describe kept entry gaps without treating microphone quiet as game inactivity."""
    if 'protected_audio' not in packet:
        return []  # Missing measurements must not be reported as quiet.
    windows = []
    for left, right in zip(plan['sections'], plan['sections'][1:]):
        if left['treatment'] == 'keep' or right['treatment'] != 'keep':
            continue
        a, b = right['start_ms'], right['end_ms']
        starts = [max(a, v['start_ms']) for v in packet['protected_audio']
                  if v['start_ms'] < b and v['end_ms'] > a]
        end = min([b, *starts])
        if end-a < 1000:
            continue
        windows.append(dict(start_ms=a, end_ms=end, mic_voice_quiet_ms=end-a,
            incoming_start_id=right['start_id'], incoming_end_id=right['end_id'],
            frame_ids=[f['id'] for f in packet['frames'] if a<=f['source_ms']<end],
            later_entry_choices=[dict(id=r['id'],source_ms=r['source_ms'],
                remaining_mic_quiet_ms=max(0,end-r['source_ms'])) for r in packet.get('boundaries',[])
                if a<r['source_ms']<=end],
            authority='measured microphone inactivity; not game silence or an automatic removal'))
    return windows
