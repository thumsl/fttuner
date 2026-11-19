"""Make the app's icons from the page's logo (fttune/web/logo.svg); their results are committed.

    uv run --no-project --with pillow python -I tuner/packaging/make_icons.py      (needs rsvg-convert)

fttune/icons/fttuner.png    the tray's icon and the Linux launcher's (256 px)
packaging/fttuner.ico       Windows: the program's and the installer's
packaging/fttuner.icns      Mac: fttuner.app's
"""
import io
import os
import subprocess

from PIL import Image

PACKAGING = os.path.dirname(os.path.abspath(__file__))
TUNER = os.path.dirname(PACKAGING)
LOGO = os.path.join(TUNER, "fttune", "web", "logo.svg")


def drawn(size, margin=0.06):
    """The logo, ``size`` pixels square, with a margin round it (a share of the size)."""
    inner = round(size * (1 - 2 * margin))
    png = subprocess.run(["rsvg-convert", "-w", str(inner), "-h", str(inner), LOGO], check=True,
                         capture_output=True).stdout
    image = Image.new("RGBA", (size, size))
    image.alpha_composite(Image.open(io.BytesIO(png)).convert("RGBA"), ((size - inner) // 2, (size - inner) // 2))
    return image


def main():
    os.makedirs(os.path.join(TUNER, "fttune", "icons"), exist_ok=True)
    drawn(256).save(os.path.join(TUNER, "fttune", "icons", "fttuner.png"), optimize=True)
    sizes = (16, 24, 32, 48, 64, 128, 256)
    drawn(256).save(os.path.join(PACKAGING, "fttuner.ico"), sizes=[(s, s) for s in sizes],
                    append_images=[drawn(s) for s in sizes[:-1]])
    drawn(1024, margin=0.1).save(os.path.join(PACKAGING, "fttuner.icns"))


if __name__ == "__main__":
    main()
