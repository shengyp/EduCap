import io, pymupdf, docx, openpyxl
from extraction import parse
pdf=pymupdf.open()
pdf.new_page().insert_text((50,50),'EduCap')
doc=docx.Document()
doc.add_paragraph('EduCap')
word=io.BytesIO()
doc.save(word)
book=openpyxl.Workbook()
book.active.append(['EduCap',123])
xls=io.BytesIO()
book.save(xls)
for name,raw in [('x.pdf',pdf.tobytes()),('x.docx',word.getvalue()),('x.xlsx',xls.getvalue()),('x.csv',b'EduCap,1')]:
    result=parse(name,raw)
    print(name,result)
    assert 'EduCap' in result[0]
assert not parse('bad.pdf',b'bad')[0]
