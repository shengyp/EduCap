"""Dataset diagnostics, lexical retrieval and reference-based scoring."""
import math
import re
import unicodedata
from collections import Counter

def norm(value):
    return ''.join(unicodedata.normalize('NFKC',str(value)).casefold().split())

def quality(rows,cols):
    seen={}
    inputs={}
    counts=Counter()
    detail=[]
    for i,row in enumerate(rows,1):
        values=tuple(norm(row.get(col,'')) for col in cols)
        issues=[]
        if not all(values):
            counts['缺字段']+=1
            issues.append('缺少 '+','.join(c for c,v in zip(cols,values) if not v))
        if values in seen:
            counts['重复行']+=1
            issues.append('与第 %s 行重复'%seen[values])
        seen.setdefault(values,i)
        if len(cols)>1 and values[0] and inputs.setdefault(values[0],values[1:])!=values[1:]:
            counts['首列相同但其他字段不同']+=1
            issues.append('同一输入含不同内容，请确认是否允许多个答案')
        if any(re.search(r'(?<!\d)1[3-9]\d{9}(?!\d)|[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?<!\d)\d{17}[\dx](?!\d)',v) for v in values):
            counts['疑似个人信息']+=1
            issues.append('请核对手机号、邮箱或证件号')
        if issues: detail.append([i,'；'.join(issues)])
    return dict(metrics={'总行数':len(rows),'未触发规则':len(rows)-len(detail),**{k:counts[k] for k in ['缺字段','重复行','首列相同但其他字段不同','疑似个人信息']}},detail=detail,headers=['行号','检查项'])

def retrieve(rows,cols,query):
    def grams(text):
        s=norm(text)
        return Counter(list(s)+[s[i:i+2] for i in range(len(s)-1)])
    q=grams(query)
    docs=[]
    freq=Counter()
    for i,row in enumerate(rows,1):
        tokens=grams(' '.join(str(row.get(c,'')) for c in cols))
        hits={term:tokens[term] for term in q if tokens[term]}
        freq.update(hits.keys())
        docs.append((i,hits,sum(tokens.values())))
    n=len(rows)
    avg=sum(d[2] for d in docs)/n or 1
    matches=[]
    for i,hits,size in docs:
        score=sum(math.log(1+(n-freq[t]+.5)/(freq[t]+.5))*cnt*2.2/(cnt+1.2*(.25+.75*size/avg)) for t,cnt in hits.items())
        if score:
            r=rows[i-1]
            matches.append([i,round(score,4),' · '.join(str(r[c])[:160] for c in cols)])
    matches.sort(key=lambda x:-x[1])
    return dict(metrics={'语料行数':n,'有字符匹配的行数':len(matches)},detail=matches[:10],headers=['行号','BM25 分数','匹配片段'])

def evaluate(rows,col,predictions,check):
    check(len(rows)==len(predictions),'预测结果必须覆盖该版本的每一条样本')
    details=[]
    exact=0
    scores=[]
    for i,row in enumerate(rows,1):
        ref=norm(row[col])
        pred=norm(predictions.get(i,''))
        check(ref and pred,f'第 {i} 条参考答案或预测为空')
        overlap=sum((Counter(ref)&Counter(pred)).values())
        score=2*overlap/(len(ref)+len(pred))
        scores.append(score)
        exact+=int(ref==pred)
        details.append([i,'一致' if ref==pred else '不一致',round(score,4),row[col],predictions[i]])
    details.sort(key=lambda x:x[2])
    return dict(metrics={'样本量':len(rows),'完全匹配率':f'{exact/len(rows):.2%}','平均字符 F1':round(sum(scores)/len(scores),4)},headers=['行号','结果','字符 F1','参考值','预测值'],detail=details)
