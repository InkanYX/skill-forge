"""Explicit defaults for the selected Sunburst model; never alter model or route."""
from copy import deepcopy


def image_parameters(model, parameters=None):
    result = deepcopy(parameters or {})
    if model == 'gpt-image-2.5-sunburst':
        result.setdefault('quality', 'high')
        result.setdefault('output_format', 'png')
    return result
