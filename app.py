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

fields=[['正文'],['问题','推理依据','结论'],['任务','优选回答','备选回答','偏好理由'],['指令','示范回答'],['词条','知识片段']]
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
    data={'me':{'name':u.username,'role':u.last_name,'admin':admin},'members':[],'logs':[]}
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
    return data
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
            if f: x['file']={'name':f.name}
            create('sources',x,f.read() if f else None)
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
            origins=[]
            for e in selected:
                x=e.body
                check(x['status']==4 and x['k']==k and x['name']==name,'请选择同一数据集的已审核样本')
                origins.append(entries('sources').get(pk=x['src']).body['src'])
                rows.append(dict(zip(fields[k],x['values']),来源编号=x['src'],位置=x['position'],审核人=x['reviewer']))
            prior=sum(s.body['name']==name for s in entries('sets'))
            version=f'v{prior+1}.0'
            check(version==p['version'],'版本已更新，请刷新重试',409)
            result=create('sets',dict(k=k,name=name,v=version,rows=rows,n=len(rows),src='、'.join(dict.fromkeys(origins))))
        for e in selected:
            x=e.body
            if kind=='sources':
                check(teacher(u) or x['author']==actor,'无权操作',403)
                if op in ['edit','remove']:
                    check(not entries('samples').filter(body__src=e.pk).exists(),'已建库的资料需保留原始信息')
                    if op=='remove':
                        e.delete()
                        continue
                    x.update(name=string(p['name'],500),src=string(p['src'],500))
                else:
                    check(x['scope']!='仅归档','仅归档的材料不能用于建库')
                    if op=='clean':
                        x['draft']='\n'.join(re.sub(' +',' ',line.strip()) for line in x['text'].splitlines()).strip()
                        check(x['draft'],'缺少可整理的正文')
                    else:
                        k,status,name=p['k'],p['status'],string(p['name'])
                        check(k in range(5) and status in [1,2])
                        check(not any(s.body['name']==name and s.body['k']!=k for s in entries('samples')),'此名称已用于其他分类')
                        create('samples',dict(k=k,name=name,status=status,src=e.pk,editor=actor,values=[x.get('draft',x['text']) if k==0 else ''],position='',note=''))
                x['changes'].append(actor+' · '+ops[op])
            elif op in ['save','submit']:
                check(x['status'] in [1,2] and editable(u,x),'当前样本不可编辑',403)
                submit=op=='submit'
                check(isinstance(p['values'],list) and len(p['values'])==len(fields[x['k']]))
                x.update(values=[string(v,1000000,submit) for v in p['values']],position=string(p['position'],500,submit),editor=actor,claimed=True)
                if submit: x['status']=3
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
