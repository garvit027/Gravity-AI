#!/usr/bin/env python3
"""Generate the Gravity AI app icon (.icns) with Pillow."""

import math
import os
import subprocess
import sys
import tempfile

from PIL import Image, ImageDraw, ImageFilter

OUT = sys.argv[1] if len(sys.argv) > 1 else "AppIcon.icns"
S = 1024


def rounded_mask(size: int, radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=radius, fill=255)
    return mask


def main() -> None:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((0, 0, S - 1, S - 1), radius=230, fill=(11, 11, 13, 255))

    glow = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse((260, 260, 840, 840), fill=(255, 107, 74, 54))
    glow = glow.filter(ImageFilter.GaussianBlur(120))
    img.alpha_composite(glow)

    # Orbit rings
    for inset, alpha, width in ((135, 170, 7), (215, 105, 5), (295, 60, 4)):
        box = (inset, inset, S - inset, S - inset)
        draw.ellipse(box, outline=(244, 241, 234, alpha), width=width)

    # Tilted orbit: draw on a transparent layer, rotate, composite.
    orbit = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    od = ImageDraw.Draw(orbit)
    od.ellipse((120, 352, 904, 672), outline=(244, 241, 234, 120), width=8)
    od.ellipse((806, 470, 846, 510), fill=(244, 241, 234, 255))
    orbit = orbit.rotate(-24, resample=Image.BICUBIC, center=(S / 2, S / 2))
    img.alpha_composite(orbit)

    # Core
    core = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    cd = ImageDraw.Draw(core)
    cd.ellipse((392, 392, 632, 632), fill=(255, 107, 74, 255))
    cd.ellipse((432, 418, 548, 534), fill=(255, 179, 150, 255))
    halo = core.filter(ImageFilter.GaussianBlur(55))
    img.alpha_composite(halo)
    img.alpha_composite(core)
    draw = ImageDraw.Draw(img)
    draw.ellipse((404, 404, 620, 620), outline=(255, 170, 140, 110), width=5)

    img.putalpha(rounded_mask(S, 230))

    with tempfile.TemporaryDirectory() as tmp:
        iconset = os.path.join(tmp, "AppIcon.iconset")
        os.makedirs(iconset, exist_ok=True)
        for size in (16, 32, 128, 256, 512):
            for scale in (1, 2):
                px = size * scale
                name = f"icon_{size}x{size}{'@2x' if scale == 2 else ''}.png"
                img.resize((px, px), Image.LANCZOS).save(os.path.join(iconset, name))
        subprocess.run(["iconutil", "-c", "icns", iconset, "-o", OUT], check=True)


if __name__ == "__main__":
    main()
