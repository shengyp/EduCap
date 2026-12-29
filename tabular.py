"""Read one tabular upload, preserving the original record numbers."""
import csv
import io
from pathlib import Path
from zipfile import ZipFile

def parse(file):
    if not file or file.size>5*1024**2:
        raise ValueError('请选择不超过 5 MB 的表格',400)
    raw=file.read()
    ext=Path(file.name).suffix.lower()
    book=None
    sheet=''
    try:
        if ext=='.xlsx':
            from openpyxl import load_workbook
            with ZipFile(io.BytesIO(raw)) as z:
                if len(z.filelist)>1000 or sum(i.file_size for i in z.filelist)>25000000:
                    raise ValueError
            book=load_workbook(io.BytesIO(raw),read_only=True,data_only=True)
            ws=next(w for w in book if w.sheet_state=='visible')
            sheet=ws.title
            rows=ws.iter_rows(values_only=True)
        elif ext in ('.csv','.tsv'):
            try:
                text=raw.decode('utf-8-sig')
            except UnicodeDecodeError:
                text=raw.decode('gb18030')
            rows=csv.reader(io.StringIO(text,newline=''),delimiter=',' if ext=='.csv' else '\t',strict=True)
        else:
            raise ValueError
        records=[]
        for idx,row in enumerate(rows,1):
            if idx>501 or len(row)>80:
                raise ValueError('每批限 500 行数据、80 列，请拆分文件',400)
            records.append(['' if x is None else str(x).strip() for x in row])
        if len(records)<2: raise ValueError('第一行须为表头，至少还需一条数据',400)
        head=records[0]
        if not all(head) or len(set(head))!=len(head) or not head:
            raise ValueError('表头不能为空或重名',400)
        return raw,sheet,head,records[1:]
    except Exception as err:
        if isinstance(err,ValueError) and err.args[-1:]==(400,): raise
        raise ValueError('表格无法读取，请检查格式、编码或加密状态',400) from err
    finally:
        if book: book.close()
