"""Find the checkout even when the entry point is under a junction."""
import os
from pathlib import Path


def repository_root(entry_file: str) -> Path:
    candidates = []
    explicit = os.environ.get('EDITORIAL_PROJECT_ROOT')
    if explicit:
        candidates.append(Path(explicit).absolute())
    # Preserve lexical parents so a junction cannot hide the enclosing checkout.
    candidates.extend([Path(entry_file).absolute().parent, Path.cwd()])
    for candidate in candidates:
        for root in [candidate, *candidate.parents]:
            if ((root/'aviutl_subtitle.py').is_file() and (root/'subtitler').is_dir()
                    and (root/'frontend/package.json').is_file()):
                return root.resolve()
    raise ValueError('Cannot locate the project checkout; run the editorial runner from the project root')
