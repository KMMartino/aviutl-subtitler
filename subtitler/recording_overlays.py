"""Source-owned recording overlays; never infer irrelevance from persistence alone."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageStat

from .frame_cache import FrameCacheLocks

VERSION = 1
REMOVABLE = {'performance_counter', 'recording_status'}
_FILTERED_IMAGES = FrameCacheLocks()


def accepted_regions(candidates: list[dict[str, Any]], frames: list[dict[str, Any]]) -> list[dict[str, Any]]:
    times = {f['id']: f['source_ms'] for f in frames}
    result = []
    for candidate in candidates:
        box = [candidate[k] for k in ('left','top','right','bottom')]
        left, top, right, bottom = box
        if (candidate['kind'] not in REMOVABLE or candidate['confidence'] < .95
                or not 0 <= left < right <= 1 or not 0 <= top < bottom <= 1
                or (right-left)*(bottom-top) > .05):
            continue
        ids = candidate['evidence_frame_ids']
        if set(ids)-times.keys() or len(ids) != len(set(ids)):
            raise ValueError('Overlay discovery borrows foreign frame evidence')
        if len(ids) < 3 or max(times[k] for k in ids)-min(times[k] for k in ids) < 60000:
            continue
        result.append(dict(id=f'overlay-{len(result):03}',kind=candidate['kind'],box=box,
                           evidence_frame_ids=ids,explanation=candidate['explanation']))
    return result


def validated_spans(regions: list[dict[str, Any]], frames: list[dict[str, Any]],
                    observations: list[dict[str, Any]], duration_ms: int) -> list[dict[str, Any]]:
    ordered = sorted(frames,key=lambda f:f['source_ms'])
    expected = {(f['id'],r['id']) for f in ordered for r in regions}
    keys = [(o['frame_id'],o['region_id']) for o in observations]
    if set(keys) != expected or len(keys) != len(expected):
        raise ValueError('Overlay validation must cover every owned frame/region exactly once')
    good = {(o['frame_id'],o['region_id']) for o in observations
            if o['state']=='recording_overlay_only' and o['confidence'] >= .95}
    result = []
    for region in regions:
        for left,right in zip(ordered,ordered[1:]):
            # Unknown, disappearance, movement or gameplay overlap suspends the entire gap.
            if (left['id'],region['id']) not in good or (right['id'],region['id']) not in good:
                continue
            a,b=left['source_ms'],right['source_ms']
            if not 0 < b-a <= 60000:
                continue
            if result and result[-1]['region_id']==region['id'] and result[-1]['end_ms']==a:
                result[-1]['end_ms']=b
            else:
                result.append(dict(region_id=region['id'],start_ms=a,end_ms=b))
        if ordered and 0 < duration_ms-ordered[-1]['source_ms'] <= 17 and (ordered[-1]['id'],region['id']) in good:
            if result and result[-1]['region_id']==region['id'] and result[-1]['end_ms']==ordered[-1]['source_ms']:
                result[-1]['end_ms']=duration_ms
    return result


def filter_image(source: Path, target_root: Path, plan: dict[str, Any], *, source_id: str,
                 source_digest: str, source_ms: int) -> Path:
    if (plan.get('version') != VERSION or plan.get('source_id') != source_id
            or plan.get('source_digest') != source_digest):
        raise ValueError('Recording-overlay plan belongs to another source or contract')
    ids = {r['region_id'] for r in plan['spans'] if r['start_ms'] <= source_ms < r['end_ms']}
    regions = [r for r in plan['regions'] if r['id'] in ids]
    if not regions:
        return source
    content = source.read_bytes()
    signature = hashlib.sha256(content+json.dumps(dict(version=VERSION,regions=regions),sort_keys=True).encode()).hexdigest()
    target=target_root/f'{signature}.png'

    def render(temporary: Path) -> None:
        with Image.open(source) as original:
            image=original.convert('RGB')
            width,height=image.size
            draw=ImageDraw.Draw(image)
            for region in regions:
                left,top,right,bottom=region['box']
                # A two-pixel native margin covers glyph antialiasing without changing the source.
                box=(max(0,math.floor(left*width)-2),max(0,math.floor(top*height)-2),
                     min(width,math.ceil(right*width)+2),min(height,math.ceil(bottom*height)+2))
                patch=original.crop(box).convert('RGB')
                fill=tuple(round(v) for v in ImageStat.Stat(patch).median)
                draw.rectangle((box[0],box[1],box[2]-1,box[3]-1),fill=fill)
            image.save(temporary)

    # Never replace a published image while another worker is reading it on Windows.
    _FILTERED_IMAGES.materialize(target, render)
    return target
