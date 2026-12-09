"""Apply the verified native scene-change contract to a selected paired join."""
from __future__ import annotations

import configparser


NATIVE_TRANSITION_TYPES = {"crossfade": 0, "dip_to_black": 14}
ADDED_TRANSITIONS = tuple(NATIVE_TRANSITION_TYPES)


def add_scene_change(
    text: str,
    sample: str,
    *,
    incoming_frame: int,
    duration_frames: int,
    media_layers: int = 4,
    transition_type: int | None = None,
) -> str:
    """Media, audio and source timing stay byte-for-byte unchanged.

    A transition changes presentation only. It cannot validate an omission or
    correct broken spoken meaning. The reference establishes visual fade only.
    """
    original = configparser.ConfigParser(interpolation=None)
    original.read_string(text)
    reference = configparser.ConfigParser(interpolation=None)
    reference.read_string(sample)
    sections = [s for s in reference.sections() if reference[s].get('_name') == 'シーンチェンジ']
    if len(sections) != 1:
        raise ValueError('One verified native scene-change filter is required')
    if type(duration_frames) is not int or not 1 <= duration_frames <= 120:
        raise ValueError('Transition duration must be between one and 120 frames')
    if type(incoming_frame) is not int or incoming_frame <= 1:
        raise ValueError('Transition needs a preceding selected passage')
    if media_layers not in (2, 4):
        raise ValueError("Expected single or paired video/audio layers")
    transition_layer = media_layers + 1
    for layer in range(1, transition_layer):
        clips = [original[s] for s in original.sections() if s.isdecimal()
                 and original[s].get('layer') == str(layer)]
        incoming = [c for c in clips if int(c['start']) == incoming_frame]
        previous = [c for c in clips if int(c['end']) == incoming_frame-1]
        if len(incoming) != 1 or len(previous) != 1 or int(incoming[0]['end']) < incoming_frame+duration_frames-1:
            raise ValueError('Native transition requires adjacent paired clips and enough incoming footage')
    transition_end = incoming_frame + duration_frames - 1
    if any(original[s].get('layer') == str(transition_layer)
           and int(original[s]['start']) <= transition_end
           and int(original[s]['end']) >= incoming_frame
           for s in original.sections() if s.isdecimal()):
        raise ValueError('Transition layer overlaps this join')
    if any(
        int(original[s].get('layer', '0')) <= transition_layer
        and original.has_section(f'{s}.0')
        and original[f'{s}.0'].get('_name') == 'テキスト'
        for s in original.sections()
        if s.isdecimal()
    ):
        raise ValueError('Text markers cannot occupy native transition media layers')
    # Copy the exact filter values; never reserialize the original EXO objects.
    filter_section = sections[0]
    items = [
        (key, str(transition_type) if key == "type" and transition_type is not None else value)
        for key, value in reference[filter_section].items()
    ]
    filter_text = '\n'.join(f'{key}={value}' for key, value in items)
    index = max(int(s) for s in original.sections() if s.isdecimal()) + 1
    return (text.rstrip() + f'\n[{index}]\nstart={incoming_frame}\n'
            f'end={incoming_frame+duration_frames-1}\nlayer={transition_layer}\n[{index}.0]\n{filter_text}\n')
