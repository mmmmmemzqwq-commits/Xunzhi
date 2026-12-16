"""Short-lived PDFium worker for the private daily-bank import path.

No user paths, links, actions or scripting are used. stdin is a bounded PDF,
stdout only normalized JPEG pages and bounded page text. Keep this module
standalone so its parent can start it with Python's isolated mode.
"""
import base64
from contextlib import closing
import io
import json
import math
import sys


def main():
    try:
        import pypdfium2 as pdfium
        from PIL import Image  # Required by PDFium's JPEG normalization.
    except ImportError:return 3
    try:
        raw=sys.stdin.buffer.read(8*1024*1024+1)
        if len(raw)>8*1024*1024:return 1
        result=[]
        with pdfium.PdfDocument(raw) as document:
            if not 1<=len(document)<=4:return 2
            for i in range(len(document)):
                with closing(document[i]) as page:
                    width,height=page.get_size()
                    if not all(math.isfinite(v) and 1<=v<=20000 for v in (width,height)):return 1
                    with closing(page.get_textpage()) as layer:
                        count=layer.count_chars()
                        text=layer.get_text_range(0,min(count,8500))[:8500] if count else ''
                    with closing(page.render(scale=min(3.3,1850/max(width,height)))) as bitmap:
                        image=bitmap.to_pil().convert('RGB')
                        for quality in (87,73,61):
                            buffer=io.BytesIO();image.save(buffer,'JPEG',quality=quality)
                            jpeg=buffer.getvalue()
                            if len(jpeg)<=1100000:break
                        else:return 1
                    result.append(dict(text=text,jpeg=base64.b64encode(jpeg).decode('ascii')))
        sys.stdout.buffer.write(json.dumps(result,ensure_ascii=True,separators=(',',':')).encode('ascii'))
        return 0
    except (ValueError,RuntimeError,OSError,pdfium.PdfiumError):return 1


if __name__=='__main__':sys.exit(main())
