#!/usr/bin/env python3
"""Generate the placeholder brand images (integration brand/ + add-on icon/logo).

A round robot vacuum seen from above (bumper, lidar turret, side brush) on a rounded
square, drawn with Pillow so there are no third-party artwork licences to worry about.
Run after changing the design: python3 scripts/make_icons.py
"""
import math
import os
from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRAND = os.path.join(ROOT, 'custom_components', 's8_local', 'brand')
ADDONS = [os.path.join(ROOT, 'addon', d) for d in ('s8_local', 's8_local_dev')]

ACCENT = (3, 169, 244)        # HA blue
BODY = (245, 247, 250)
EDGE = (38, 50, 56)


def robot(size, dark=False, background=True):
    s = 4  # supersample
    n = size * s
    img = Image.new('RGBA', (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    if background:
        d.rounded_rectangle([0, 0, n - 1, n - 1], radius=int(n * 0.22),
                            fill=(28, 35, 40) if dark else ACCENT)
    c, r = n / 2, n * 0.38
    body = (58, 70, 80) if dark else BODY
    edge = (200, 210, 215) if dark else EDGE
    w = max(1, int(n * 0.03))
    # side brush: 3 solid spokes at the front-left, drawn first so the body covers the hub side
    bx, by = c - r * 0.62, c - r * 0.62
    for k in range(3):
        a = math.radians(135 + k * 120)
        d.line([bx, by, bx + r * 0.28 * math.cos(a), by - r * 0.28 * math.sin(a)],
               fill=edge, width=max(1, int(r * 0.06)))
    d.ellipse([c - r, c - r, c + r, c + r], fill=body, outline=edge, width=w)
    # front bumper arc
    d.arc([c - r * 0.86, c - r * 0.86, c + r * 0.86, c + r * 0.86], 200, 340, fill=edge, width=w)
    # lidar turret
    t = r * 0.24
    d.ellipse([c - t, c - r * 0.45 - t, c + t, c - r * 0.45 + t], fill=ACCENT if dark else edge)
    # buttons
    b = r * 0.07
    for dx in (-r * 0.18, r * 0.18):
        d.ellipse([c + dx - b, c + r * 0.35 - b, c + dx + b, c + r * 0.35 + b], fill=edge)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def logo(height, dark=False):
    icon = robot(height, dark, background=True)
    text = '360 S8 Local'
    try:
        font = ImageFont.truetype('DejaVuSans-Bold.ttf', int(height * 0.42))
    except OSError:
        font = ImageFont.load_default()
    probe = ImageDraw.Draw(Image.new('RGBA', (1, 1)))
    tw = probe.textbbox((0, 0), text, font=font)[2]
    img = Image.new('RGBA', (height + int(height * 0.25) + tw, height), (0, 0, 0, 0))
    img.paste(icon, (0, 0), icon)
    ImageDraw.Draw(img).text((height + int(height * 0.25), height * 0.25), text, font=font,
                             fill=(230, 235, 238) if dark else EDGE)
    return img


def main():
    os.makedirs(BRAND, exist_ok=True)
    robot(256).save(os.path.join(BRAND, 'icon.png'))
    robot(512).save(os.path.join(BRAND, 'icon@2x.png'))
    robot(256, dark=True).save(os.path.join(BRAND, 'dark_icon.png'))
    robot(512, dark=True).save(os.path.join(BRAND, 'dark_icon@2x.png'))
    logo(128).save(os.path.join(BRAND, 'logo.png'))
    logo(256).save(os.path.join(BRAND, 'logo@2x.png'))
    logo(128, dark=True).save(os.path.join(BRAND, 'dark_logo.png'))
    logo(256, dark=True).save(os.path.join(BRAND, 'dark_logo@2x.png'))
    for a in ADDONS[:1]:  # add-on store: icon.png 128x128, logo.png ~250x100; dev copy via sync_dev_addon.py
        robot(128).save(os.path.join(a, 'icon.png'))
        logo(100).save(os.path.join(a, 'logo.png'))
    print('icons written')


if __name__ == '__main__':
    main()
