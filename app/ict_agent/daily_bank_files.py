"""Bounded local preparation. Uploaded formats are never opened in office apps."""
import base64
import binascii
from dataclasses import dataclass
import io
import json
from pathlib import Path, PurePosixPath
import re
import struct
import subprocess
import sys
import unicodedata
import zipfile
import zlib

from .answer_attachments import _docx
from .identity import AccessError

MAX_FILE = 8 * 1024 * 1024
MAX_B64 = 4 * ((MAX_FILE + 2) // 3)
UPLOAD_BODY_LIMIT = MAX_B64 + 8192
MAX_PARTS = 4
MAX_PART_TEXT = 8500
MAX_JPEG = 1100000
FORMATS = {'jpg':'JPEG','jpeg':'JPEG','png':'PNG','webp':'WEBP'}
SIGNATURES = {'JPEG':b'\xff\xd8\xff','PNG':b'\x89PNG\r\n\x1a\n'}
EXTENSIONS = FORMATS.keys() | {'pdf','docx'}
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
M = '{http://schemas.openxmlformats.org/officeDocument/2006/math}'
R = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
P = '{http://schemas.openxmlformats.org/package/2006/relationships}'
UNREADABLE = '[UNREADABLE EQUATION]'


@dataclass(frozen=True)
class SourcePart:
    text: str
    jpeg: bytes | None = None


def decode_upload(filename, encoded):
    if not isinstance(filename,str):raise AccessError('invalid_daily_bank_filename')
    name = unicodedata.normalize('NFC',filename).strip()
    if (not 1<=len(name)<=120 or name.startswith('.') or name.endswith('.') or
        any(c in '/\\<>:"|?*' or unicodedata.category(c) in ('Cc','Cf','Cs') for c in name)):
        raise AccessError('invalid_daily_bank_filename')
    ext = name.rpartition('.')[2].lower() if '.' in name else ''
    if ext not in EXTENSIONS:raise AccessError('unsupported_daily_bank_format',415)
    if not isinstance(encoded,str) or not encoded:raise AccessError('invalid_daily_bank_file')
    if len(encoded)>MAX_B64:raise AccessError('daily_bank_file_too_large',413)
    try:raw = base64.b64decode(encoded,validate=True)
    except (ValueError,binascii.Error):raise AccessError('invalid_daily_bank_file',415) from None
    if len(raw)>MAX_FILE:raise AccessError('daily_bank_file_too_large',413)
    return name,ext,raw


def _image(raw, fmt):
    if fmt in SIGNATURES and not raw.startswith(SIGNATURES[fmt]):raise AccessError('invalid_daily_bank_file',415)
    if fmt=='WEBP' and (raw[:4]!=b'RIFF' or raw[8:12]!=b'WEBP' or int.from_bytes(raw[4:8],'little')!=len(raw)-8):
        raise AccessError('invalid_daily_bank_file',415)
    try:from PIL import Image, ImageOps
    except ImportError:raise AccessError('daily_bank_document_reader_unavailable',503) from None
    try:
        with Image.open(io.BytesIO(raw),formats=[fmt]) as image:
            if image.format!=fmt or getattr(image,'n_frames',1)!=1:raise AccessError('invalid_daily_bank_file',415)
            if min(image.size)<1 or max(image.size)>10000 or image.width*image.height>24000000:
                raise AccessError('daily_bank_image_dimensions',422)
            image.load()
            image=ImageOps.exif_transpose(image)
            image.thumbnail((1850,1850),Image.Resampling.LANCZOS)
            # Both transparent and indexed transparent documents render over white.
            if 'A' in image.getbands() or 'transparency' in image.info:
                alpha=image.convert('RGBA');flat=Image.new('RGB',alpha.size,'white');flat.paste(alpha,mask=alpha.getchannel('A'))
            else:flat=image.convert('RGB')
            for quality in (86,73,61):
                buffer=io.BytesIO();flat.save(buffer,'JPEG',quality=quality)
                content=buffer.getvalue()
                if len(content)<=MAX_JPEG:return content
    except AccessError:raise
    except Image.DecompressionBombError:raise AccessError('daily_bank_image_dimensions',422) from None
    except (OSError,SyntaxError,ValueError,OverflowError,TypeError,struct.error,zlib.error):
        raise AccessError('invalid_daily_bank_file',415) from None
    raise AccessError('daily_bank_image_dimensions',422)


def _pdf(raw):
    if not re.match(rb'%PDF-(?:1\.[0-7]|2\.0)[\r\n]',raw) or not raw.rstrip().endswith(b'%%EOF'):
        raise AccessError('invalid_daily_bank_file',415)
    try:
        # A malformed native file cannot crash the ICT listener. No filenames,
        # file actions, network lookups, or user arguments reach the renderer.
        child = subprocess.run([sys.executable,'-I',str(Path(__file__).with_name('daily_bank_pdf.py').resolve())],
            input=raw,capture_output=True,timeout=18,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
    except subprocess.TimeoutExpired:raise AccessError('daily_bank_pdf_timeout',422) from None
    except OSError:raise AccessError('daily_bank_document_reader_unavailable',503) from None
    if child.returncode==2:raise AccessError('daily_bank_too_many_pages',422)
    if child.returncode==3:raise AccessError('daily_bank_document_reader_unavailable',503)
    if child.returncode or len(child.stdout)>MAX_PARTS*(2*MAX_JPEG+8*MAX_PART_TEXT):
        raise AccessError('invalid_daily_bank_file',415)
    try:
        parts = json.loads(child.stdout)
        if not isinstance(parts,list) or not 1<=len(parts)<=MAX_PARTS:raise ValueError
        result=[]
        for item in parts:
            text,jpeg=item['text'],base64.b64decode(item['jpeg'],validate=True)
            if not isinstance(text,str) or len(text)>MAX_PART_TEXT or not jpeg.startswith(b'\xff\xd8\xff') or len(jpeg)>MAX_JPEG:
                raise ValueError
            result.append(SourcePart(text,jpeg))
        return result
    except (KeyError,TypeError,ValueError):raise AccessError('invalid_daily_bank_file',415) from None


def _word_text(node,depth=0):
    """Keep ordinary runs and simple OMML math; never silently flatten fractions."""
    if depth>32:return UNREADABLE
    tag=node.tag
    if tag in (W+'t',M+'t'):return node.text or ''
    if tag in (W+'tab',W+'br'):return ' '
    if tag in (W+'drawing',W+'pict',W+'object'):return ''
    if tag.endswith('Pr'):return ''
    def child(name):
        found=node.find(M+name)
        return _word_text(found,depth+1) if found is not None else ''
    if tag==M+'f':return f'({child("num")})/({child("den")})'
    if tag in (M+'sSup',M+'sSub',M+'sSubSup'):
        base=f'({child("e")})';power=child('sup');sub=child('sub')
        return base+(f'_({sub})' if sub else '')+(f'^({power})' if power else '')
    if tag==M+'rad':
        degree=child('deg');value=child('e')
        return f'root_{degree}({value})' if degree else f'√({value})'
    if tag.startswith(M) and tag[len(M):] not in {'oMath','oMathPara','num','den','r','e','deg','sup','sub'}:
        return UNREADABLE
    return ''.join(_word_text(c,depth+1) for c in node)


def _word(raw):
    if not _docx(raw):raise AccessError('invalid_daily_bank_file',415)
    try:from defusedxml import ElementTree as xml, DefusedXmlException
    except ImportError:raise AccessError('daily_bank_document_reader_unavailable',503) from None
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            def read_xml(name,limit):
                info=archive.getinfo(name)
                if info.file_size>limit:raise AccessError('daily_bank_document_too_long',422)
                return xml.fromstring(archive.read(info),forbid_dtd=True)
            document = read_xml('word/document.xml',2*1024*1024)
            body=document.find(W+'body')
            if document.tag!=W+'document' or body is None:raise ValueError
            links={}
            if 'word/_rels/document.xml.rels' in archive.namelist():
                for row in read_xml('word/_rels/document.xml.rels',256*1024).iter(P+'Relationship'):
                    target=row.get('Target','');path=PurePosixPath(target)
                    if (row.get('TargetMode','Internal')=='Internal' and row.get('Type','').endswith('/image')
                            and path.parts and path.parts[0]=='media' and len(path.parts)==2 and '\\' not in target):
                        links[row.get('Id')]='word/'+path.as_posix()
            parts=[];lines=[];length=0;text_length=0;seen=set()
            def flush():
                nonlocal lines,length
                if lines:parts.append(SourcePart('\n'.join(lines)));lines=[];length=0
            for paragraph in body.iter(W+'p'):
                line=_word_text(paragraph).strip()
                text_length+=len(line)+1
                if len(line)>MAX_PART_TEXT or text_length>MAX_PARTS*MAX_PART_TEXT:
                    raise AccessError('daily_bank_document_too_long',422)
                if line:
                    if length+len(line)+1>MAX_PART_TEXT:flush()
                    lines.append(line);length+=len(line)+1
                for node in paragraph.iter():
                    target=links.get(node.get(R+'embed'))
                    if target is None or target in seen:continue
                    fmt=FORMATS.get(PurePosixPath(target).suffix.lower().lstrip('.'))
                    if fmt is None:continue  # Vector and linked media are never fetched or executed.
                    if len(parts)>=MAX_PARTS:raise AccessError('daily_bank_too_many_pages',422)
                    info=archive.getinfo(target)
                    if info.file_size>MAX_FILE:raise AccessError('daily_bank_file_too_large',413)
                    parts.append(SourcePart('\n'.join(lines),_image(archive.read(info),fmt)))
                    seen.add(target);lines=[];length=0
                if len(parts)>MAX_PARTS:raise AccessError('daily_bank_too_many_pages',422)
            flush()
            if len(parts)>MAX_PARTS:raise AccessError('daily_bank_too_many_pages',422)
            return parts
    except AccessError:raise
    except (xml.ParseError,DefusedXmlException,ValueError,KeyError,OSError,RuntimeError,EOFError,zipfile.BadZipFile,struct.error,zlib.error):
        raise AccessError('invalid_daily_bank_file',415) from None


def source_parts(ext,raw):
    if ext in FORMATS:return [SourcePart('',_image(raw,FORMATS[ext]))]
    if ext=='pdf':return _pdf(raw)
    if ext=='docx':return _word(raw)
    raise AccessError('unsupported_daily_bank_format',415)
