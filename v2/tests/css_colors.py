"""sRGB parsing and WCAG contrast for stylesheet tests."""

import re


def rgb(value: str, tokens: dict, under=(255, 255, 255)) -> tuple[float, float, float]:
    """A CSS colour as sRGB 0-255: #rrggbb, var(--token), or rgba() laid over `under`."""
    value = value.strip()
    token = re.fullmatch(r'var\((--[\w-]+)\)', value)
    if token:
        return rgb(tokens[token.group(1)], tokens, under)
    if re.fullmatch(r'#[0-9a-fA-F]{6}', value):
        return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))
    rgba = re.fullmatch(r'rgba?\(([^)]*)\)', value)
    assert rgba, f'unreadable colour {value!r}'
    parts = [float(part) for part in re.split(r'[\s,/]+', rgba.group(1).strip()) if part]
    alpha = parts[3] if len(parts) > 3 else 1.0
    return tuple(alpha * parts[i] + (1 - alpha) * under[i] for i in range(3))


def contrast(first, second) -> float:
    def luminance(rgb):
        channels = [c / 255 for c in rgb]
        channels = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
        return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]
    light, dark = sorted((luminance(first), luminance(second)), reverse=True)
    return (light + 0.05) / (dark + 0.05)
