"""Small-file text extraction. Keep the original even when extraction fails."""
import io
import sys
from pathlib import Path
from zipfile import ZipFile

LIMIT = 500000
FORMATS = {'.pdf','.docx','.xlsx','.txt','.md','.csv','.tsv'}

def extract(raw, ext):
    if ext in {'.txt','.md','.csv','.tsv'}:
        if raw.startswith((b'\xff\xfe',b'\xfe\xff')):
            return raw.decode('utf-16')
        try:
            return raw.decode('utf-8-sig')
        except UnicodeDecodeError:
            return raw.decode('gb18030')
    if ext=='.pdf':
        import pymupdf
        with pymupdf.open(stream=raw,filetype='pdf') as pdf:
            if pdf.needs_pass or len(pdf)>200:
                raise ValueError
            for n,page in enumerate(pdf,1):
                text=page.get_text(sort=True).strip()
                if text:
                    yield_line(f'【第 {n} 页】\n{text}')
        return
    with ZipFile(io.BytesIO(raw)) as z:
        if len(z.filelist)>3000 or sum(x.file_size for x in z.filelist)>40000000:
            raise ValueError
    if ext=='.docx':
        from docx import Document
        for block in Document(io.BytesIO(raw)).iter_inner_content():
            if hasattr(block,'rows'):
                for row in block.rows:
                    yield_line('\t'.join(c.text for c in row.cells))
            else:
                yield_line(block.text)
    if ext=='.xlsx':
        from openpyxl import load_workbook
        book=load_workbook(io.BytesIO(raw),read_only=True,data_only=True)
        try:
            for sheet in book:
                if sheet.sheet_state!='visible': continue
                if (sheet.max_column or 0)>512 or (sheet.max_row or 0)>50000: raise ValueError
                first=True
                for row in sheet.iter_rows(values_only=True):
                    if all(v is None for v in row): continue
                    if first: yield_line('【工作表 '+sheet.title+'】')
                    first=False
                    yield_line('\t'.join('' if v is None else str(v) for v in row))
        finally:
            book.close()

def yield_line(line):
    if buffer.tell()+len(line)>LIMIT: raise ValueError
    buffer.write(line+'\n')

def parse(name,raw):
    import subprocess
    ext=Path(name).suffix.lower()
    if ext not in FORMATS: return '', '仅保存原件，请另附转写稿或事件表'
    if len(raw)>10*1024**2: return '', '超过 10 MB，仅保存原件'
    try:
        result=subprocess.run([sys.executable,__file__,ext],input=raw,capture_output=True,timeout=12,check=True)
        text=result.stdout.decode('utf8')
        if not text.strip(): return '', '未提取到文字，请人工转写或先做 OCR'
        return text, '已提取 '+str(len(text))+' 字符，请对照原件核查'
    except (subprocess.SubprocessError,UnicodeError,OSError):
        return '', '提取失败或超限，原件已保留，请检查加密、格式和大小'

if __name__=='__main__':
    buffer=io.StringIO()
    text=extract(sys.stdin.buffer.read(),sys.argv[1]) or buffer.getvalue()
    if len(text)>LIMIT or '\0' in text: raise ValueError
    sys.stdout.buffer.write(text.strip().encode('utf8'))
