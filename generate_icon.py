"""
Generates modern Windows application icon (icon.ico and icon.png).
Features a vibrant orange arrow pointing downwards on a sleek dark rounded badge.
"""

from PIL import Image, ImageDraw, ImageFilter


def create_multistep_icon():
    # Render at high resolution (1024x1024) for crisp antialiasing
    size = 1024
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 1. Background: Sleek rounded squircle
    margin = 48
    corner_radius = 220
    rect = [margin, margin, size - margin, size - margin]

    # Draw dark rounded badge
    badge_color = (24, 24, 26, 255)
    border_color = (60, 60, 64, 255)
    draw.rounded_rectangle(rect, radius=corner_radius, fill=badge_color, outline=border_color, width=12)

    # Subtle inner highlight circle/glow
    glow_img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow_img)
    glow_draw.ellipse([260, 260, 764, 764], fill=(249, 115, 22, 50))
    glow_img = glow_img.filter(ImageFilter.GaussianBlur(80))
    img.alpha_composite(glow_img)

    # 2. Draw Vibrant Downward Orange Arrow
    # Arrow coordinates:
    # Stem: centered rectangle
    # Head: downwards triangle
    arrow_img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    arrow_draw = ImageDraw.Draw(arrow_img)

    # Coordinates
    stem_w = 160
    stem_top = 230
    stem_bot = 540
    cx = size // 2

    stem_left = cx - stem_w // 2
    stem_right = cx + stem_w // 2

    # Draw stem with rounded top
    arrow_draw.rounded_rectangle([stem_left, stem_top, stem_right, stem_bot], radius=24, fill=(249, 115, 22, 255))

    # Arrowhead triangle points
    head_left = cx - 290
    head_right = cx + 290
    head_top = 510
    head_bottom = 760

    arrow_points = [
        (head_left, head_top),
        (head_right, head_top),
        (cx, head_bottom),
    ]
    arrow_draw.polygon(arrow_points, fill=(249, 115, 22, 255))

    # Add a sleek bottom tray / platform bar to emphasize download
    tray_y = 820
    tray_h = 36
    tray_w = 420
    tray_left = cx - tray_w // 2
    tray_right = cx + tray_w // 2
    arrow_draw.rounded_rectangle([tray_left, tray_y, tray_right, tray_y + tray_h], radius=18, fill=(234, 88, 12, 255))

    # Add shadow behind arrow
    shadow_img = arrow_img.copy()
    shadow_img = shadow_img.filter(ImageFilter.GaussianBlur(24))
    # Dim shadow
    r, g, b, a = shadow_img.split()
    a = a.point(lambda p: int(p * 0.45))
    shadow_img = Image.merge("RGBA", (Image.new("L", (size, size), 0), Image.new("L", (size, size), 0), Image.new("L", (size, size), 0), a))

    # Composite: Base + Shadow + Arrow
    final_img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    final_img.alpha_composite(img)
    final_img.alpha_composite(shadow_img)
    final_img.alpha_composite(arrow_img)

    # Save PNG
    png_path = "icon.png"
    final_img.save(png_path, "PNG")

    # Generate multi-resolution ICO file
    sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    ico_images = [final_img.resize(s, Image.Resampling.LANCZOS) for s in sizes]
    ico_path = "icon.ico"
    ico_images[0].save(ico_path, format="ICO", sizes=sizes, append_images=ico_images[1:])

    print(f"Generated {png_path} and {ico_path} successfully!")


if __name__ == "__main__":
    create_multistep_icon()
