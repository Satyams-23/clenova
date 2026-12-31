"""Draw the Clenova icon: a neon gradient ring shaped like a C, on a dark rounded square.

    python packaging/make_icon.py   ->  packaging/clenova.ico (16..256 px) + clenova.png
"""
import math
import os

from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
STOPS = [(0x00, 0xE5, 0xFF), (0x7B, 0x5C, 0xFF), (0xFF, 0x2E, 0x97)]  # cyan -> violet -> pink


def grad(t: float):
    if t < 0.5:
        a, b, t = STOPS[0], STOPS[1], t * 2
    else:
        a, b, t = STOPS[1], STOPS[2], (t - 0.5) * 2
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def draw(size: int = 1024) -> Image.Image:
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    bg = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(bg).rounded_rectangle([0, 0, size - 1, size - 1], radius=size * 0.22, fill=(16, 9, 32, 255))
    img.alpha_composite(bg)

    ring = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(ring)
    c, r, w = size / 2, size * 0.30, size * 0.105
    start, end = 50, 320  # the gap on the right makes the "C"
    steps = 240
    for i in range(steps):
        a0 = start + (end - start) * i / steps
        a1 = start + (end - start) * (i + 1.5) / steps
        d.arc([c - r, c - r, c + r, c + r], a0, a1, fill=grad(i / steps) + (255,), width=int(w))
    mid = r - w / 2  # Pillow draws arc width INWARD from the bounding circle
    for ang, t in ((start, 0.0), (end, 1.0)):  # round caps on the ring's centre line
        x, y = c + mid * math.cos(math.radians(ang)), c + mid * math.sin(math.radians(ang))
        rr = w / 2
        d.ellipse([x - rr, y - rr, x + rr, y + rr], fill=grad(t) + (255,))

    glow = ring.filter(ImageFilter.GaussianBlur(size * 0.035))
    img.alpha_composite(glow)
    img.alpha_composite(ring)
    # sparkle dot inside the C
    dot = size * 0.07
    ImageDraw.Draw(img).ellipse([c - dot, c - dot, c + dot, c + dot], fill=(244, 238, 255, 255))
    return img


if __name__ == "__main__":
    big = draw(1024)
    big.resize((512, 512), Image.LANCZOS).save(os.path.join(HERE, "clenova.png"))
    big.save(os.path.join(HERE, "clenova.ico"), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote clenova.ico + clenova.png")
