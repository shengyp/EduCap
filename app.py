import sys, os, json, secrets, re, uuid
from pathlib import Path
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'vendor'))
DATA=ROOT/os.environ.get('EDUDATA_DIR','data')
DATA.mkdir(exist_ok=True)
key=DATA/'secret'
if not key.exists(): key.write_text(secrets.token_hex(48))
from django.conf import settings
settings.configure(SECRET_KEY=key.read_text(),ROOT_URLCONF=__name__,ALLOWED_HOSTS=['localhost','127.0.0.1'],
    INSTALLED_APPS=['django.contrib.contenttypes','django.contrib.auth','django.contrib.sessions'],
    DATABASES={'default':{'ENGINE':'django.db.backends.sqlite3','NAME':DATA/'edu.sqlite3','OPTIONS':{'transaction_mode':'IMMEDIATE','timeout':15}}},
    MIDDLEWARE=['django.middleware.security.SecurityMiddleware','django.contrib.sessions.middleware.SessionMiddleware','django.middleware.csrf.CsrfViewMiddleware','django.contrib.auth.middleware.AuthenticationMiddleware','django.middleware.clickjacking.XFrameOptionsMiddleware'],
    SESSION_COOKIE_NAME='edu_local',CSRF_COOKIE_NAME='edu_csrf',SESSION_COOKIE_SAMESITE='Strict',
    DATA_UPLOAD_MAX_MEMORY_SIZE=12*1024**2,TIME_ZONE='Asia/Shanghai',USE_TZ=False)
import django
django.setup()
from django.db import connection,models,transaction
from django.contrib.auth import login,logout,authenticate
from django.contrib.auth.models import User
from django.http import HttpResponse,JsonResponse
from django.urls import path
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.cache import never_cache
from django.core.management import call_command

class Entry(models.Model):
    kind=models.CharField(max_length=16,db_index=True)
    body=models.JSONField()
    revision=models.IntegerField(default=1)
    binary=models.BinaryField(null=True)
    created=models.DateTimeField(auto_now_add=True)
    class Meta: app_label='edu'

from schemas import templates, keys, validate_sample
ops=dict(account='创建成员',add='登记素材',edit='编辑资料',remove='删除资料',clean='保存整理稿',build='创建样本',save='暂存样本',submit='提交审核',approve='审核通过',reject='退回修正',publish='发布版本',report='登记评测')
def check(ok,msg='输入内容有误',code=400):
    if not ok: raise ValueError(msg,code)
def string(s,n=200,required=True):
    check(isinstance(s,str) and len(s)<=n and (not required or s.strip()),f'请检查必填字段和长度（最多 {n} 字符）')
    return s.strip()
def entries(kind):
    return Entry.objects.filter(kind=kind).defer('binary').order_by('-id')
def create(kind,body,binary=None):
    return Entry.objects.create(kind=kind,body=body,binary=binary)
def teacher(u): return u.is_superuser or u.is_staff
def editable(u,x):
    return teacher(u) or (x['status']==2 and not x.get('claimed')) or x['editor']==u.username
def state(u):
    if not u.is_authenticated: return {'setup':not User.objects.exists()}
    admin=u.is_superuser
    data={'templates':templates,'me':{'name':u.username,'role':u.last_name,'admin':admin},'members':[],'logs':[]}
    if admin:
        data['members']=list(User.objects.values_list('username','last_name'))
        data['logs']=[f'{e.created:%m-%d %H:%M} · {e.body}' for e in entries('log')[:200]]
    ids=set()
    for kind in ['samples','sources','sets','reports']:
        rows=data[kind]=[]
        for e in entries(kind):
            x=e.body
            if kind=='reports':
                rows.append(x)
                continue
            if kind=='samples':
                if not editable(u,x): continue
                ids.add(x['src'])
            if kind=='sources' and not teacher(u) and x['author']!=u.username and e.id not in ids: continue
            rows.append(dict(x,id=e.id,rev=e.revision))
    data['campaigns']=crowd_state(u)
    data['students']=list(User.objects.filter(last_name='学生',is_active=True).values_list('username',flat=True)) if teacher(u) else []
    data['runs']=[e.body for e in entries('diagnostic').filter(body__user=u.username)[:15]]
    data['tasks']=task_list(u)
    return data

def task_list(u):
    rows=[]
    for e in entries('task'):
        x=dict(e.body)
        votes=x.pop('votes')
        x['id']=e.pk
        x['mine']=votes.get(u.username)
        x['groups']={}
        for role in ['教师','学生']:
            scores=[r['scores'] for r in votes.values() if r['role']==role]
            x['groups'][role]=dict(n=len(scores),means=[round(sum(col)/len(col),2) for col in zip(*scores)])
        if teacher(u):
            x['feedback']=[dict(role=r['role'],text=r['note']) for r in votes.values() if r['note']]
        rows.append(x)
    return rows

def benchmark(u,op,p):
    from collections import Counter
    if op=='task':
        check(teacher(u),'仅教师可创建任务',403)
        ds=entries('sets').filter(pk=p['dataset']).first()
        check(ds,'请选择真实发布的版本')
        idx=p['row']
        check(type(idx)==int and 0<=idx<len(ds.body['rows']))
        col=p['column']
        check(col in keys(ds.body),'请选择有效的参考字段')
        dims=p['dims']
        check(isinstance(dims,list) and 1<=len(dims)<=6,'请填写 1 至 6 个维度')
        dims=[string(v,40) for v in dims]
        check(len(set(dims))==len(dims),'维度不能重复')
        answer=string(p['answer'],20000)
        def norm(t): return ''.join(t.split()).casefold()
        a,b=norm(answer),norm(ds.body['rows'][idx][col])
        check(a and b,'参考内容与待评回答均不能为空')
        overlap=sum((Counter(a)&Counter(b)).values())
        x=dict(name=string(p['name']),dataset=ds.pk,row=idx,column=col,dims=dims,
            model=string(p['model']),answer=answer,rubric=string(p['rubric'],2000),
            machine=round(10*overlap/(len(a)+len(b)),2),exact=a==b,
            votes={},owner=u.username,closed=False)
        e=create('task',x)
    else:
        e=entries('task').filter(pk=p['id']).first()
        check(e,'任务不存在',404)
        x=e.body
        check(not x['closed'],'任务已结束',409)
        if op=='finish':
            check(teacher(u) and (u.is_superuser or x['owner']==u.username),'只有发起人或管理员可结束',403)
            x['closed']=True
        else:
            scores=p['scores']
            check(isinstance(scores,list) and len(scores)==len(x['dims']) and all(type(n)==int and 0<=n<=5 for n in scores),'每项需填写 0 至 5 的整数')
            x['votes'][u.username]=dict(role='教师' if teacher(u) else '学生',scores=scores,note=string(p['note'],1000,False))
        e.save(update_fields=['body'])
    create('log',u.username+' · '+{'task':'创建评测','rate':'提交评分','finish':'结束评测'}[op]+' '+x['name'])
    return e.pk
def prepare(req,p):
    from extraction import parse
    check(req.user.is_authenticated,'请先登录',401)
    check(len(req.FILES)<=100)
    prepared={}
    for i,f in req.FILES.items():
        raw=f.read()
        prepared[i]=(raw,*parse(f.name,raw))
    req.prepared=prepared

def import_table(req,p,op,table):
    import hashlib
    raw,sheet,head,rows=table
    k,v=p['k'],p['variant']
    check(type(k)==int and k in range(5) and type(v)==int and v in range(len(templates[k])))
    spec=dict(k=k,variant=v)
    cols=keys(spec)
    if op=='headers':
        return dict(head=head,sheet=sheet,n=len(rows))
    name=string(p['name'])
    source=string(p['source'],500)
    scope=p['scope']
    check(scope in ['项目内使用','团队共享'])
    mapping=p['mapping']
    check(isinstance(mapping,list) and len(mapping)==len(cols) and all(type(i)==int and i in range(len(head)) for i in mapping) and len(set(mapping))==len(cols),'请为每个字段选择不同的列')
    seen=set()
    for entry in entries('samples'):
        x=entry.body
        if x['name']==name:
            check((x['k'],x.get('variant',0))==(k,v),'该数据集已使用其他模板，请更换名称')
            seen.add(tuple(x['values']))
    accepted=[]
    issues=[]
    for i,row in enumerate(rows,2):
        try:
            check(len(row)==len(head),'列数与表头不一致')
            a=[row[j] for j in mapping]
            check(all(a),'缺少必填字段：'+'、'.join(c for c,t in zip(cols,a) if not t))
            check(all(len(t)<=50000 for t in a),'单个字段最多五万字')
            validate_sample(dict(spec,values=a),check)
            check(tuple(a) not in seen,'与本批或同名数据集的样本重复')
            seen.add(tuple(a))
            accepted.append([i,a])
        except ValueError as err:
            issues.append([i,err.args[0]])
    digest=hashlib.sha256(raw+json.dumps([name,source,scope,k,v,mapping,accepted]).encode()).hexdigest()
    if op=='preview':
        return dict(issues=issues,accepted=accepted,cols=cols,digest=digest)
    check(digest==p['digest'],'文件或已有数据发生变化，请重新检查',409)
    check(accepted,'没有可导入的样本')
    batch='B-'+uuid.uuid4().hex[:12]
    actor=req.user.username
    filename=req.FILES['0'].name
    src=create('sources',dict(name=filename,type='批量样本表',file={'name':filename},src=source,
        scope=scope,author=actor,batch=batch,session=sheet,text='',
        changes=['逐行导入 · '+templates[k][v][0]],parseInfo=f'导入 {len(accepted)} 条，跳过 {len(issues)} 条'),raw)
    for i,a in accepted:
        pos=f'{sheet} 第 {i} 行' if sheet else f'第 {i} 条记录（含表头）'
        create('samples',dict(spec,name=name,status=3,editor=actor,position=pos,src=src.pk,values=a,note=''))
    create('log',actor+' · 批量送审 '+name+' · '+batch+' · '+str(len(accepted)))
    return batch

def crowd_state(u):
    tasks={}
    for task in entries('campaign'):
        x=task.body
        names=x['students']
        if not teacher(u) and u.username not in names: continue
        tasks[task.pk]=dict(x,id=task.pk,students=names if teacher(u) else [u.username],work=[])
    for e in entries('submission'):
        x=e.body
        if x['campaign'] in tasks and (teacher(u) or x['author']==u.username):
            tasks[x['campaign']]['work'].append(dict(x,id=e.pk,rev=e.revision))
    return list(tasks.values())

def crowd(req,op,p):
    from datetime import datetime
    now=datetime.now().strftime('%Y-%m-%d %H:%M')
    u=req.user
    actor=u.username
    if op=='campaign':
        check(teacher(u),'只有教师可发布征集',403)
        names=p['students']
        check(isinstance(names,list) and 0<len(names)<=500 and
              User.objects.filter(username__in=names,is_active=True,last_name='学生').count()==len(names),'请选择有效的学生账号')
        task=create('campaign',dict(name=string(p['name'],100),type=string(p['type'],60),
            instruction=string(p['instruction'],3000),owner=actor,students=names,created=now,closed=False))
        action='发布征集'
    else:
        task=entries('campaign').filter(pk=p['id']).first()
        check(task,'征集不存在',404)
        spec=task.body
        check(not spec['closed'],'征集已经结束',409)
        if op=='contribute':
            check(not teacher(u) and actor in spec['students'],'未分派此任务',403)
            e=entries('submission').filter(body__campaign=task.id,body__author=actor).first()
            if e:
                check(e.body['status']=='退回' and e.revision==p['rev'],'已提交或内容已更新，请刷新',409)
            check(p['scope'] in ('项目内使用','团队共享','仅归档'))
            text=string(p['text'],50000)
            body=dict(campaign=task.pk,author=actor,name=string(p['name']),src=string(p['src'],500),type=spec['type'],
                      scope=p['scope'],description=text,status='待验收',updated=now,note='')
            if not e: e=Entry(kind='submission',body=body)
            else: e.revision+=1
            if '0' in req.FILES:
                e.binary,body['text'],body['parseInfo']=req.prepared['0']
                body['file']={'name':req.FILES['0'].name}
            elif e.body.get('file') and not p.get('drop'):
                for key in ('file','text','parseInfo'): body[key]=e.body[key]
            else:
                e.binary=None
                body['text']=text
            e.body=body
            e.save()
            action='提交征集资料'
        else:
            check(teacher(u) and (u.is_superuser or spec['owner']==actor),'仅发起人或管理员可以操作',403)
            if op=='endCampaign':
                check(not entries('submission').filter(body__campaign=task.pk,body__status__in=['待验收','退回']).exists(),'仍有待验收或退回的资料')
                task.body['closed']=True
                task.save(update_fields=['body'])
                action='结束征集'
            else:
                e=entries('submission').filter(pk=p['work'],body__campaign=task.pk).first()
                check(e and e.revision==p['rev'] and e.body['status']=='待验收','资料状态已变化，请刷新',409)
                x=e.body
                x.update(note=string(p['note'],1000,op=='returnWork'),reviewer=actor,updated=now)
                if op=='acceptWork':
                    source=dict(x,batch='C-'+str(task.pk),session=spec['name'],changes=[x['author']+' 提交',actor+' 验收'])
                    src=create('sources',source,e.binary)
                    x.update(sourceId=src.pk,status='已入库')
                    e.binary=None
                    action='征集验收'
                else:
                    x['status']='退回'
                    action='退回征集资料'
                e.revision+=1
                e.save(update_fields=['revision','body','binary'])
    create('log',actor+' · '+action+' · '+task.body['name'])
    return task.pk

def timestamp():
    from datetime import datetime
    return datetime.now().strftime('%Y-%m-%d %H:%M')

def release(u,p,first,additions):
    name=first['name']
    versions=list(entries('sets').filter(body__name=name))
    last=versions[0] if versions else None
    version=f'v{len(versions)+1}.0'
    check(version==p['version'],'已有新版本，请刷新后重试',409)
    base=next((s for s in versions if s.pk==p.get('base')),None)
    check(not last or base,'请指定要继承的版本')
    previous=base.body['rows'] if base else []
    keep=p.get('keep',list(range(len(previous))))
    check(isinstance(keep,list) and all(type(i)==int and 0<=i<len(previous) for i in keep) and len(set(keep))==len(keep))
    rows=[previous[i] for i in sorted(keep)]+additions
    check(rows,'版本至少需要一条样本')
    check(not last or rows!=last.body['rows'],'内容没有变化')
    def index(items):
        return {tuple(r[k] for k in keys(first)) for r in items}
    before=index(last.body['rows']) if last else set()
    after=index(rows)
    check(len(after)==len(rows),'存在重复样本，请移除重复内容后再发布')
    ids=set(r['来源编号'] for r in rows)
    sources=[e.body['src'] for e in entries('sources').filter(pk__in=ids)]
    note=string(p.get('note',''),500,False)
    result=create('sets',dict(k=first['k'],variant=first.get('variant',0),name=name,v=version,
        rows=rows,n=len(rows),src='、'.join(dict.fromkeys(sources)),author=u.username,date=timestamp(),
        note=note or ('首次发布' if not last else '更新样本'),base=base.body['v'] if base else '',
        added=len(after-before),removed=len(before-after)))
    return result

def diagnostics(req,p):
    import diagnostics as metrics
    check(req.user.is_authenticated,'请先登录',401)
    mode=p['mode']
    if p.get('id') is None:
        check(mode in ['quality','search'],'模型评测须选择已发布版本')
        from tabular import parse
        _,_,cols,records=parse(req.FILES.get('0'))
        check(all(len(r)==len(cols) for r in records),'部分行列数不一致，请检查表格')
        rows=[dict(zip(cols,r)) for r in records]
        label=req.FILES['0'].name
    else:
        ds=entries('sets').filter(pk=p['id']).first()
        check(ds,'版本不存在')
        rows=ds.body['rows']
        cols=keys(ds.body)
        label=ds.body['name']+' '+ds.body['v']
    if mode=='quality':
        report=metrics.quality(rows,cols)
    elif mode=='search':
        query=string(p['query'],200)
        report=metrics.retrieve(rows,cols,query)
        label+=' · '+query
    else:
        check(mode=='model' and p['column'] in cols)
        from tabular import parse
        def score_file(file):
            _,_,head,records=parse(file)
            check('样本编号' in head and '预测结果' in head,'请保留样本编号和预测结果两列')
            predictions={}
            for row in records:
                check(len(row)==len(head),'预测文件列数不一致')
                idx=row[head.index('样本编号')]
                check(idx.startswith(str(ds.pk)+'-'),'样本编号与当前版本不匹配')
                i=int(idx.split('-',1)[1])
                check(1<=i<=len(rows) and i not in predictions,'编号重复或越界')
                predictions[i]=row[head.index('预测结果')]
            return metrics.evaluate(rows,p['column'],predictions,check)
        report=score_file(req.FILES.get('0'))
        label+=' · '+string(p['model'])+' · '+p['column']
        if '1' in req.FILES:
            other=score_file(req.FILES['1'])
            label+=' 对比 '+string(p['other'])
            by_id={row[0]:row for row in other['detail']}
            report['headers']=['行号','基线匹配','基线 F1','参考值','基线输出','对比匹配','对比 F1','对比输出']
            for row in report['detail']:
                target=by_id[row[0]]
                row.extend([target[1],target[2],target[4]])
            report['metrics'].update({'对比完全匹配率':other['metrics']['完全匹配率'],'对比平均字符 F1':other['metrics']['平均字符 F1'],
                '匹配率变化（百分点）':round(100*sum((r[5]=='一致')-(r[1]=='一致') for r in report['detail'])/len(rows),2)})
    report.update(label=label,mode=mode,date=timestamp())
    if p.get('id') and mode!='search':
        create('diagnostic',dict(user=req.user.username,dataset=ds.id,**report))
    return report

def change(req,op,p):
    u=req.user
    if op=='login':
        u=authenticate(username=string(p['name']),password=string(p['password']))
        check(u,'账号或密码不正确',401)
        login(req,u)
        return
    if op=='logout':
        logout(req)
        return
    if op in ('setup','account'):
        first=op=='setup'
        check(not User.objects.exists() if first else u.is_superuser,'无权创建账号',403)
        name=string(p['name'],32)
        check(re.fullmatch(r'[\w.-]+',name) and not User.objects.filter(username=name).exists(),'账号已存在或含特殊字符')
        pw=string(p['password'])
        check(len(pw)>=8 and pw!=name,'密码至少 8 位且不能与账号相同')
        role='管理员' if first else p['role']
        check(role in ['教师','学生','管理员'])
        new=User.objects.create_user(name,password=pw,last_name=role,is_staff=role!='学生',is_superuser=role=='管理员')
        if first: login(req,new)
        create('log',(new if first else u).username+' · 创建成员 '+name+' · '+role)
        return
    check(u.is_authenticated,'登录已过期，请刷新页面',401)
    actor=u.username
    if op=='revise':
        check(teacher(u),'需要教师权限',403)
        base=entries('sets').filter(pk=p['base']).first()
        check(base,'版本不存在')
        result=release(u,p,base.body,[])
        create('log',actor+' · 迭代 '+result.body['name']+' '+result.body['v'])
        return result.pk
    if op in ('campaign','contribute','acceptWork','returnWork','endCampaign'): return crowd(req,op,p)
    if op in ('task','rate','finish'): return benchmark(u,op,p)
    check(op in ops)
    check(teacher(u) or op in ['add','edit','remove','save','submit'],'权限不足',403)
    detail=''
    if op=='add':
        items=p['items']
        check(isinstance(items,list) and 1<=len(items)<=100,'每次请提交 1 至 100 份资料')
        batch='B-'+uuid.uuid4().hex[:12]
        check(p['scope'] in ['项目内使用','团队共享','仅归档'])
        for i,item in enumerate(items):
            f=req.FILES.get(str(i))
            x=dict(name=string(item['name'],500),type=string(item['type']),text=string(item.get('text',''),1000000,not f),
                   src=string(p['src'],500),session=string(p['session'],200,False),scope=p['scope'],author=actor,batch=batch,changes=[string(p['mode'])])
            raw=None
            if f:
                x['file']={'name':f.name}
                raw,x['text'],x['parseInfo']=req.prepared[str(i)]
            create('sources',x,raw)
        detail=batch
    elif op=='report':
        a=p['a']
        check(isinstance(a,list) and len(a)==11)
        a=[string(v,2000,i!=10) for i,v in enumerate(a)]
        check(any(a[1]==e.body['name']+' '+e.body['v'] for e in entries('sets')),'数据集版本不存在')
        check(0<=float(a[4])<=5 and re.fullmatch('[1-9][0-9]*',a[5]) and re.fullmatch('[12][0-9]{3}',a[9]))
        a[4]+=' / 5'
        create('reports',a)
        detail=a[0]
    else:
        refs=p['refs']
        kind='sources' if op in ['edit','remove','clean','build'] else 'samples'
        check(isinstance(refs,list) and 1<=len(refs)<=500,'每批最多处理 500 条')
        selected=list(entries(kind).filter(pk__in=[i for i,r in refs]))
        check(len(selected)==len(refs) and all([e.pk,e.revision] in refs for e in selected),'记录已变动，请刷新后重试',409)
        detail=','.join(str(e.pk) for e in selected)
        if op=='publish':
            first=selected[0].body
            k,name=first['k'],first['name']
            rows=[]
            for e in selected:
                x=e.body
                check(x['status']==4 and x.get('variant',0)==first.get('variant',0) and x['k']==k and x['name']==name,'请选择同一数据集的已审核样本')
                rows.append(dict(zip(keys(x),x['values']),来源编号=x['src'],位置=x['position'],审核人=x['reviewer']))
            result=release(u,p,first,rows)
        for e in selected:
            x=e.body
            if kind=='sources':
                check(teacher(u) or x['author']==actor,'无权操作',403)
                if op in ['edit','remove']:
                    check(not entries('samples').filter(body__src=e.pk).exists(),'已建库的资料需保留原始信息')
                    check(not x.get('campaign'),'已验收的资料需保留原始登记信息')
                    if op=='remove':
                        e.delete()
                        continue
                    x.update(name=string(p['name'],500),src=string(p['src'],500))
                else:
                    check(x['scope']!='仅归档','仅归档的材料不能用于建库')
                    if op=='clean':
                        x['draft']='\n'.join(re.sub(' +',' ',line.strip()) for line in x['text'].splitlines()).strip()
                        if 'drafts' in p:
                            x['draft']=string(p['drafts'][str(e.pk)],1000000)
                        check(x['draft'],'缺少可整理的正文')
                    else:
                        k,status,name=p['k'],p['status'],string(p['name'])
                        variant=p.get('variant',0)
                        check(type(k)==int and k in range(5) and status in [1,2])
                        check(type(variant)==int and variant in range(len(templates[k])),'模板不存在')
                        check(not any(s.body['name']==name and s.body.get('variant',0)!=variant for s in entries('samples')),'同名数据集须沿用原模板，请修改名称或模板')
                        check(not any(s.body['name']==name and s.body['k']!=k for s in entries('samples')),'此名称已用于其他分类')
                        create('samples',dict(k=k,variant=variant,name=name,status=status,src=e.pk,editor=actor,values=[x.get('draft',x['text']) if k==0 else ''],position='',note=''))
                x['changes'].append(actor+' · '+ops[op])
            elif op in ['save','submit']:
                check(x['status'] in [1,2] and editable(u,x),'当前样本不可编辑',403)
                submit=op=='submit'
                check(isinstance(p['values'],list) and len(p['values'])==len(keys(x)))
                x.update(values=[string(v,1000000,submit) for v in p['values']],position=string(p['position'],500,submit),editor=actor,claimed=True)
                if submit:
                    validate_sample(x,check)
                    x['status']=3
            elif op in ['approve','reject']:
                check(x['status']==3 and x['editor']!=actor,'只能复核他人提交的待审核样本',403)
                x.update(note=string(p['note'],2000,op=='reject'),status=4 if op=='approve' else 1,reviewer=actor)
            else:
                x.update(status=5,set=result.pk)
            e.revision+=1
            e.save(update_fields=['body','revision'])
    create('log',actor+' · '+ops[op]+' '+detail)
    return detail

@never_cache
@ensure_csrf_cookie
def api(req,op):
    try:
        if req.method=='GET' and op=='state': return JsonResponse(state(req.user))
        check(req.method=='POST','请求方法错误',405)
        p=json.loads(req.POST['data'])
        if op=='diagnose': return JsonResponse({'preview':diagnostics(req,p)})
        if op in ('headers','preview','import'):
            check(req.user.is_authenticated and teacher(req.user),'仅教师可批量送审',403)
            from tabular import parse
            table=parse(req.FILES.get('0'))
            with transaction.atomic():
                result=import_table(req,p,op,table)
                if op!='import': return JsonResponse({'preview':result})
                return JsonResponse(dict(state(req.user),result=result))
        if op in ('add','contribute'): prepare(req,p)
        with transaction.atomic():
            result=change(req,op,p)
            return JsonResponse(dict(state(req.user),result=result))
    except (KeyError,ValueError,TypeError,IndexError,OverflowError) as ex:
        msg,code=ex.args if isinstance(ex,ValueError) and len(ex.args)==2 and isinstance(ex.args[1],int) else ('请检查提交的内容',400)
        return JsonResponse({'error':msg},status=code)
@never_cache
def download(req,pk):
    u=req.user
    if not u.is_authenticated: return HttpResponse(status=401)
    e=entries('sources').filter(pk=pk).first()
    if not e:
        e=entries('submission').filter(pk=pk).first()
        if e and e.body.get('sourceId'): e=entries('sources').filter(pk=e.body['sourceId']).first()
    if not e or not e.body.get('file'): return HttpResponse(status=404)
    if not teacher(u) and e.body['author']!=u.username and not any(editable(u,s.body) for s in entries('samples').filter(body__src=pk)):
        return HttpResponse(status=403)
    from django.utils.http import content_disposition_header
    return HttpResponse(bytes(e.binary),content_type='application/octet-stream',headers={'Content-Disposition':content_disposition_header(True,e.body['file']['name'])})
urlpatterns=[path('',never_cache(lambda req:HttpResponse((ROOT/'index.html').read_bytes()))),path('api/file/<int:pk>',download),path('api/<str:op>',api)]
def init():
    call_command('migrate',interactive=False,verbosity=0)
    if Entry._meta.db_table not in connection.introspection.table_names():
        with connection.schema_editor() as schema: schema.create_model(Entry)
if __name__=='__main__':
    init()
    from django.core.wsgi import get_wsgi_application
    from waitress import serve
    serve(get_wsgi_application(),host='127.0.0.1',port=1797,max_request_body_size=64*1024**2)
