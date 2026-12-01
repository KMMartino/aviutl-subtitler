"""Display narration-led parents without altering selected child media."""
from typing import Any

from .models import ExoMarker
from .exo import time_to_frame


def coincident_fact_markers(facts: list[ExoMarker], rate: int = 60) -> list[ExoMarker]:
    """Statements anchored to the same displayed frame share its marker."""
    groups: dict[int, list[ExoMarker]] = {}
    for fact in facts:
        groups.setdefault(time_to_frame(fact.start_time,rate),[]).append(fact)
    return [ExoMarker(min(f.start_time for f in group), max(f.end_time for f in group),
                      '\n'.join(dict.fromkeys(f.text for f in group)))
            for _,group in sorted(groups.items())]


def insert_label(clip: dict[str, Any]) -> str:
    if 'source_audio' not in clip:
        return '原音候補：'+clip['purpose_ja']
    narrator={'continue':'ナレ継続','pause':'ナレ休止'}[clip['narrator']]
    audio={'none':'元音なし','microphone':'配信者音声のみ','gameplay':'ゲーム音のみ','both':'配信者＋ゲーム音'}[clip['source_audio']]
    return f'差込［{narrator}／{audio}］：'+clip['purpose_ja']


def consolidation_reference_rows(rows: list[dict[str, Any]], parents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keep a parent's source reference continuous; original inserts remain recommendations."""
    result=[dict(row) for row in rows]
    for parent in parents:
        a,b=parent['start_ms'],parent['end_ms']
        children=[row for row in result if row['start_ms']<b and row['end_ms']>a]
        if not children or children[0]['start_ms']!=a or children[-1]['end_ms']!=b:
            raise ValueError('Consolidation edges must match selected child edges')
        merged=dict(children[0],start_ms=a,end_ms=b,treatment='narrate',
                    narration_purpose=parent['purpose_ja'],facts=[fact for row in children for fact in row['facts']])
        result=[row for row in result if row['end_ms']<=a or row['start_ms']>=b]+[merged]
        result.sort(key=lambda row:row['start_ms'])
    return result


def consolidation_markers(rows: list[dict[str, Any]], parents: list[dict[str, Any]], *, rate: int = 60) -> tuple[list[ExoMarker], list[ExoMarker]]:
    if rate <= 0:
        raise ValueError('Positive frame rate required')
    timeline=[]
    cursor=0.0
    for row in rows:
        a,b=row['start_ms'],row['end_ms']
        duration=(time_to_frame(b/1000,rate)-time_to_frame(a/1000,rate))/rate
        timeline.append((a,b,cursor,duration))
        cursor+=duration

    def project(a: float,b: float) -> tuple[float,float] | None:
        spans=[(offset+(time_to_frame(max(a,lo)/1000,rate)-time_to_frame(lo/1000,rate))/rate,
                offset+(time_to_frame(min(b,hi)/1000,rate)-time_to_frame(lo/1000,rate))/rate)
               for lo,hi,offset,_ in timeline if max(a,lo)<min(b,hi)]
        return (spans[0][0],spans[-1][1]) if spans else None

    broad=[]
    inserts=[]
    for i,p in enumerate(parents,1):
        span=project(p['start_ms'],p['end_ms'])
        if span is None:
            raise ValueError('Narration parent has no selected source footage')
        if p.get('sequence_contract_version')==3:
            broad.append(ExoMarker(*span,f'ナレーション{i}：'+p['purpose_ja']))
            for number,point in enumerate(p['points'],1):
                for support in point['supports']:
                    projected=project(support['start_ms'],support['end_ms'])
                    if projected is None:
                        raise ValueError('Outline support has no source footage')
                    inserts.append(ExoMarker(*projected,f'要点{i}.{number}：'+point['text_ja']))
            continue
        label='連続ナレーション' if p.get('sequence_contract_version')==2 else 'ナレーション'
        broad.append(ExoMarker(*span,f'{label}{i}：'+p['purpose_ja']))
        for c in p['original_clips']:
            if not p['start_ms']<=c['start_ms']<c['end_ms']<=p['end_ms']:
                raise ValueError('Original insert outside narration parent')
            clip=project(c['start_ms'],c['end_ms'])
            if clip is None:
                raise ValueError('Original insert has no selected footage')
            inserts.append(ExoMarker(*clip,insert_label(c)))
        if p['handoff_hint_ja']:
            inserts.append(ExoMarker(max(span[0],span[1]-2),span[1],'接続案：'+p['handoff_hint_ja']))
    return broad,inserts
