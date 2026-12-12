"""Make an image-only ("scanned") copy of a public-domain manual: rasterize each page at 200 dpi,
grayscale, slight rotation, no text layer. Output: corpus/<dst_id>/source.pdf."""
import sys
from pathlib import Path
import pymupdf

root, src_id, dst_id = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
src = pymupdf.open(root / "corpus" / src_id / "source.pdf")
out = pymupdf.open()
for page in src:
    pix = page.get_pixmap(dpi=200, colorspace=pymupdf.csGRAY)
    new = out.new_page(width=page.rect.width, height=page.rect.height)
    new.insert_image(new.rect, stream=pix.tobytes("jpeg", jpg_quality=70), rotate=0)
dst = root / "corpus" / dst_id
dst.mkdir(parents=True, exist_ok=True)
out.save(dst / "source.pdf", garbage=4, deflate=True)
print("pages", out.page_count, "text chars on page 5:", len(out[4].get_text().strip()))
