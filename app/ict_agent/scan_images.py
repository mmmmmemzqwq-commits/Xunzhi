"""Bounded actual raster decoding in the existing owned Chromium sandbox; no OCR."""
import base64,hashlib,json,struct,time,zlib
from .chromium_pdf import _OwnedBrowser,_SLOTS,PrintError
MAX_IMAGE=8*1024*1024

def image_header(raw,mime):
 if not isinstance(raw,bytes) or not 32<=len(raw)<=MAX_IMAGE:raise ValueError('scan_image_size')
 width=height=None
 if mime=='image/png' and raw.startswith(b'\x89PNG\r\n\x1a\n'):
  pos=8;seen=[]
  while pos+12<=len(raw):
   size=struct.unpack('>I',raw[pos:pos+4])[0];kind=raw[pos+4:pos+8];end=pos+12+size
   if end>len(raw) or zlib.crc32(raw[pos+4:pos+8+size])&0xffffffff!=struct.unpack('>I',raw[pos+8+size:end])[0]:raise ValueError('scan_image_invalid')
   if not seen and (kind!=b'IHDR' or size!=13):raise ValueError('scan_image_invalid')
   if kind==b'IHDR':
    if seen:raise ValueError('scan_image_invalid')
    width,height=struct.unpack('>II',raw[pos+8:pos+16])
   seen.append(kind);pos=end
   if kind==b'IEND':
    if size or pos!=len(raw) or b'IDAT' not in seen:raise ValueError('scan_image_invalid')
    break
  if not seen or seen[-1]!=b'IEND':raise ValueError('scan_image_invalid')
 elif mime=='image/jpeg' and raw.startswith(b'\xff\xd8') and raw.endswith(b'\xff\xd9'):
  pos=2
  while pos+4<=len(raw):
   if raw[pos]!=255:raise ValueError('scan_image_invalid')
   while pos<len(raw) and raw[pos]==255:pos+=1
   if pos>=len(raw):break
   marker=raw[pos];pos+=1
   if marker in (0xd9,0xda):break
   if marker in (0x01,*range(0xd0,0xd8)):continue
   size=struct.unpack('>H',raw[pos:pos+2])[0]
   if size<2 or pos+size>len(raw):raise ValueError('scan_image_invalid')
   if marker in (0xc0,0xc1,0xc2):
    if size<8:raise ValueError('scan_image_invalid')
    height,width=struct.unpack('>HH',raw[pos+3:pos+7])
   pos+=size
 else:raise ValueError('scan_image_type')
 if not width or not height or max(width,height)>12000 or width*height>24000000:raise ValueError('scan_image_pixels')
 return width,height

def preview_image(raw,mime):
 width,height=image_header(raw,mime)
 if not _SLOTS.acquire(timeout=2):raise ValueError('scan_decoder_busy')
 browser=None
 try:
  try:browser=_OwnedBrowser()
  except (PrintError,OSError):raise ValueError('scan_decoder_unavailable') from None
  browser.deadline=min(browser.deadline,time.monotonic()+20);browser.ws.deadline=browser.deadline
  data=base64.b64encode(raw).decode('ascii')
  expression="""(async()=>{const raw=atob(%s),bytes=new Uint8Array(raw.length);for(let i=0;i<raw.length;i++)bytes[i]=raw.charCodeAt(i);
   const bitmap=await createImageBitmap(new Blob([bytes],{type:%s}),{imageOrientation:'from-image'});
   const width=bitmap.width,height=bitmap.height,scale=Math.min(1,2400/Math.max(width,height));
   const c=document.createElement('canvas');c.width=Math.max(1,Math.round(width*scale));c.height=Math.max(1,Math.round(height*scale));
   const x=c.getContext('2d');x.fillStyle='white';x.fillRect(0,0,c.width,c.height);x.drawImage(bitmap,0,0,c.width,c.height);bitmap.close();
   return {width:c.width,height:c.height,oriented_width:width,oriented_height:height,data:c.toDataURL('image/jpeg',.86).split(',')[1]};})()"""%(json.dumps(data),json.dumps(mime))
  v=browser.evaluate(expression)
  if not isinstance(v,dict) or (v['oriented_width'],v['oriented_height']) not in ((width,height),(height,width)) or browser.unexpected:raise ValueError('scan_image_decode_failed')
  preview=base64.b64decode(v.pop('data'),validate=True)
  if len(preview)>4*1024*1024 or not preview.startswith(b'\xff\xd8'):raise ValueError('scan_preview_size')
  return dict(**v,original_width=width,original_height=height,preview_bytes=preview,preview_sha256=hashlib.sha256(preview).hexdigest(),
              decoder='chromium-imagebitmap-exif-v1',external_requests=browser.unexpected)
 except (PrintError,OSError,KeyError,TypeError) as exc:raise ValueError('scan_image_decode_failed') from None
 finally:
  try:
   if browser:browser.close()
  finally:_SLOTS.release()
