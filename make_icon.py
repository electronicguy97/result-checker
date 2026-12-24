"""Draws src/icon.ico: a page with a check mark."""
from PIL import Image, ImageDraw

S = 256
image = Image.new("RGBA", (S, S))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((12, 12, 244, 244), 48, fill="#1f5fbf")
draw.rounded_rectangle((64, 44, 192, 212), 14, fill="white")
draw.line((90, 132, 118, 162, 168, 100), fill="#17692b", width=22, joint="curve")
image.save("src/icon.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])
