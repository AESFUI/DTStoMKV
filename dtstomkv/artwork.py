"""Find a local cover and prepare one static overlay for the whole recording."""
from pathlib import Path

IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png", ".webp")
LAYOUTS = {"color": "Только цвет", "left": "Обложка слева", "background": "Изображение на фоне",
           "video": "Видео на фоне"}


def image_candidates(source):
    stems = (source.stem.casefold(), "cover", "folder", "front")
    matches = [p for p in source.parent.iterdir()
               if p.suffix.lower() in IMAGE_EXTENSIONS and p.stem.casefold() in stems and p.is_file()]
    return sorted(matches, key=lambda p: (stems.index(p.stem.casefold()),
                                          IMAGE_EXTENSIONS.index(p.suffix.lower()), p.name))


def prepare_artwork(source, layout, image, size, work, log):
    """Return the effective layout, falling back only for automatic discovery."""
    if layout not in LAYOUTS:
        raise ValueError("Неизвестный режим оформления")
    if layout in ("color", "video"):
        return layout

    from PIL import Image, ImageOps

    paths = [Path(image).expanduser()] if image else image_candidates(source)
    for path in paths:
        try:
            with Image.open(path, formats=("JPEG", "PNG", "WEBP")) as original:
                picture = ImageOps.exif_transpose(original).convert("RGBA")
                if layout == "left":
                    scale = min(size[0] * 0.36 / picture.width, size[1] * 0.64 / picture.height)
                    target = tuple(max(1, round(n * scale)) for n in picture.size)
                    picture = picture.resize(target, Image.Resampling.LANCZOS)
                else:
                    picture = ImageOps.fit(picture, size, method=Image.Resampling.LANCZOS)
                    # Keep even white photos within the palette's brightness limit.
                    picture = picture.point([round(i * 0.47) for i in range(256)] * 3 +
                                            [round(i * 0.40) for i in range(256)])
        except (OSError, ValueError, Image.DecompressionBombError) as error:
            message = f"Не удалось загрузить изображение {path}: {error}"
            if image:
                raise ValueError(message) from error
            log(message)
            continue
        picture.save(work / "artwork.png", compress_level=1)
        log(f"{LAYOUTS[layout]}: {path}")
        return layout

    log("Обложка не найдена или недоступна. Используется только цвет.")
    return "color"
