"""Desenha o ícone em várias resoluções para a barra de tarefas."""
from pathlib import Path

from PIL import Image, ImageDraw

image = Image.new("RGBA", (256, 256))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((3, 3, 252, 252), 57, fill="#0D1625")
draw.rounded_rectangle((70, 32, 134, 188), 32, fill="#F4F8FF")
draw.ellipse((49, 120, 155, 226), fill="#F4F8FF")
draw.rounded_rectangle((84, 46, 120, 177), 18, fill="#0D1625")
draw.ellipse((63, 134, 141, 212), fill="#0D1625")
draw.rounded_rectangle((92, 81, 112, 182), 10, fill="#63E6CA")
draw.ellipse((73, 144, 131, 202), fill="#63E6CA")
for i in range(4):
    y = 51 + 30 * i
    draw.rounded_rectangle((152, y, 206 if i % 2 == 0 else 183, y + 11), 5, fill="#63E6CA")
Path("build").mkdir(exist_ok=True)
image.save("build/TM947SD.ico", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])
