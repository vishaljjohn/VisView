"""Draws the app icon (the viewer's colour-ring logo on a dark rounded square) as an .iconset for iconutil."""
import math, os, sys
from PIL import Image, ImageDraw, ImageFilter

def ring(size):
    S = size * 4  # draw large, then shrink for smooth edges
    im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    m = int(S * 0.1)   # macOS icon grid: art inside ~80%
    bg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(bg).rounded_rectangle([m, m, S - m, S - m], radius=int(S * 0.18), fill=(24, 24, 27, 255))
    im.alpha_composite(bg)
    stops = [(0, (255, 122, 89)), (0.2, (255, 194, 51)), (0.4, (76, 195, 138)), (0.6, (59, 130, 246)), (0.8, (168, 85, 247)), (1, (255, 122, 89))]
    def col(t):
        for (a, ca), (b, cb) in zip(stops, stops[1:]):
            if t <= b:
                f = (t - a) / (b - a); return tuple(int(ca[i] + (cb[i] - ca[i]) * f) for i in range(3))
        return stops[-1][1]
    cx = cy = S / 2; R = S * 0.29; r = S * 0.12
    px = im.load()
    for y in range(int(cy - R) - 1, int(cy + R) + 2):
        for x in range(int(cx - R) - 1, int(cx + R) + 2):
            d = math.hypot(x - cx, y - cy)
            if r <= d <= R:
                t = ((math.atan2(y - cy, x - cx) / (2 * math.pi)) + 1 + 200 / 360 - 0.25) % 1
                c = col(t); px[x, y] = c + (255,)
    return im.resize((size, size), Image.LANCZOS)

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
base = ring(1024)
for s in (16, 32, 128, 256, 512):
    base.resize((s, s), Image.LANCZOS).save(os.path.join(out, "icon_%dx%d.png" % (s, s)))
    base.resize((s * 2, s * 2), Image.LANCZOS).save(os.path.join(out, "icon_%dx%d@2x.png" % (s, s)))
