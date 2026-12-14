"""Uygulama ikonunu (1024x1024 PNG) çizer: solda ses dalgası, sağda metin satırları.

Kullanım: python make_icon.py cikti.png
"""
import sys

from PIL import Image, ImageDraw

SIZE = 1024
SCALE = 4  # kenarları yumuşatmak için büyük çizip küçült
S = SIZE * SCALE


def lerp(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def main(out_path):
    # Arka plan: dikey mavi-mor degrade
    bg = Image.new("RGB", (S, S))
    top, bottom = (72, 110, 245), (120, 70, 220)
    draw = ImageDraw.Draw(bg)
    for y in range(S):
        draw.line([(0, y), (S, y)], fill=lerp(top, bottom, y / S))

    # macOS tarzı yuvarlatılmış kare maske (kenarlarda boşluk bırakarak)
    margin = int(S * 0.09)
    mask = Image.new("L", (S, S), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [margin, margin, S - margin, S - margin], radius=int(S * 0.19), fill=255)

    icon = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    icon.paste(bg, (0, 0), mask)
    d = ImageDraw.Draw(icon)
    white = (255, 255, 255, 255)
    soft = (255, 255, 255, 170)

    # Ses dalgası çubukları
    heights = [0.14, 0.26, 0.40, 0.26, 0.34, 0.18]
    bar_w = int(S * 0.034)
    gap = int(S * 0.024)
    x = int(S * 0.19)
    cy = S // 2
    for h in heights:
        half = int(S * h / 2)
        d.rounded_rectangle([x, cy - half, x + bar_w, cy + half], radius=bar_w // 2, fill=white)
        x += bar_w + gap

    # Ok
    ax = x + int(S * 0.005)
    d.polygon([(ax, cy - int(S * 0.04)), (ax + int(S * 0.05), cy), (ax, cy + int(S * 0.04))], fill=soft)

    # Metin satırları
    lx = ax + int(S * 0.085)
    line_h = int(S * 0.04)
    widths = [0.19, 0.15, 0.19, 0.11]
    y = cy - int(S * 0.15)
    for w in widths:
        d.rounded_rectangle([lx, y, lx + int(S * w), y + line_h], radius=line_h // 2, fill=white)
        y += int(S * 0.085)

    icon.resize((SIZE, SIZE), Image.LANCZOS).save(out_path)


if __name__ == "__main__":
    main(sys.argv[1])
