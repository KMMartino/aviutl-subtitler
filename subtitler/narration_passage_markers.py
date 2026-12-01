"""Show one broad marker for contiguous references to one declared narration idea."""
from dataclasses import replace

from .models import ExoMarker


def cohesive_narration_markers(
    markers: list[ExoMarker], owner_ids: list[str], *, rate: int = 60,
) -> list[ExoMarker]:
    """Merge presentation only; never change selected media or factual anchors."""
    if len(markers) != len(owner_ids) or rate <= 0:
        raise ValueError("Narration markers need matching owners and a positive rate")
    result: list[ExoMarker] = []
    previous_owner = ""
    for marker, owner in zip(markers, owner_ids):
        if not owner or marker.start_time >= marker.end_time:
            raise ValueError("Narration marker needs its owner and positive duration")
        if (result and owner == previous_owner and marker.text == result[-1].text
                and round(marker.start_time * rate) == round(result[-1].end_time * rate)):
            result[-1].end_time = marker.end_time
        else:
            result.append(replace(marker))
        previous_owner = owner
    return result
