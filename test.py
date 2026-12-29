import tempfile, os
with tempfile.TemporaryDirectory() as tmp:
    os.environ['EDUDATA_DIR']=tmp
    import app
    from django.test import Client
    app.init()
    c=Client(HTTP_HOST='localhost')
    def post(op,expected=200,files={},**kw):
        r=c.post('/api/'+op,dict(data=app.json.dumps(kw),**files))
        assert r.status_code==expected,(op,r.status_code,r.content[:200])
        return r.json()
    def refs(x): return [[x['id'],x['rev']]]
    pw='test-only-984'
    post('setup',name='a',password=pw)
    post('account',name='b',password=pw,role='教师')
    post('account',name='c',password=pw,role='学生')
    from django.core.files.uploadedfile import SimpleUploadedFile
    x=post('add',items=[dict(name='资料',type='教材',text='abc  def')],scope='项目内使用',mode='上传',session='',src='来源',files={'0':SimpleUploadedFile('x.txt',b'abc  def')})['sources'][0]
    assert c.get('/api/file/'+str(x['id'])).content==b'abc  def'
    y=post('clean',refs=refs(x))['sources'][0]
    assert y['draft']=='abc def'
    y=post('clean',refs=refs(y),drafts={str(y['id']):'脱敏版本'})['sources'][0]
    assert y['draft']=='脱敏版本'
    assert c.get('/api/file/'+str(x['id'])).content==b'abc  def'
    post('remove',409,refs=refs(x))
    z=post('build',refs=refs(y),**{'k':0,'name':'教材','status':1})['samples'][0]
    post('publish',400,refs=refs(z),version='v1.0')
    z=post('submit',refs=refs(z),values=['正文'],position='第一页')['samples'][0]
    post('approve',403,refs=refs(z),note='')
    post('logout')
    assert not post('login',name='c',password=pw)['sources']
    post('approve',403,refs=refs(z),note='')
    post('logout')
    post('login',name='b',password=pw)
    z=post('approve',refs=refs(z),note='')['samples'][0]
    s=post('publish',refs=refs(z),version='v1.0')['sets'][0]
    assert s['rows'][0]['正文']=='正文'
    post('report',a=['任务','教材 v1.0','教师','模型','4','1','报告','清单','方法','2026',''])
    from schemas import templates
    pending=[]
    for k,group in enumerate(templates):
        for variant,(name,columns,tip) in enumerate(group):
            values=['内容'+str(i) for i in range(len(columns.split('|')))]
            y=c.get('/api/state').json()['sources'][0]
            sample=post('build',refs=refs(y),k=k,variant=variant,status=1,name=name)['samples'][0]
            if (k,variant) in [(1,1),(2,1),(2,2),(3,2),(2,0)]:
                post('submit',400,refs=refs(sample),position='1',values=['9']*len(values))
            if (k,variant)==(1,1): values[1]='步骤1\n步骤2'
            if (k,variant)==(2,1): values[1]='优\n良\n中'
            if (k,variant)==(2,2): values[2]='4.5'
            if (k,variant)==(3,2): values[0]='用户：一\n助手：二\n用户：三\n助手：四'
            pending.append((post('submit',refs=refs(sample),position='1',values=values)['samples'][0],columns,values))
    post('logout')
    post('login',name='a',password=pw)
    for sample,columns,values in pending:
        approved=post('approve',refs=refs(sample),note='')['samples']
        current=next(x for x in approved if x['id']==sample['id'])
        version=post('publish',refs=refs(current),version='v1.0')['sets'][0]
        assert all(version['rows'][0][key]==value for key,value in zip(columns.split('|'),values))
    payload=dict(name='评测',dataset=s['id'],row=0,column='正文',answer='正文',dims=['准确','清晰'],model='测试',rubric='满分5')
    t=post('task',**payload)['tasks'][0]
    assert t['machine']==5
    tid=t['id']
    post('rate',id=tid,scores=[4,3],note='教师意见')
    post('logout')
    post('login',name='c',password=pw)
    post('task',403,**payload)
    post('finish',403,id=tid)
    post('rate',400,id=tid,scores=[6,1],note='')
    post('rate',id=tid,scores=[1,2],note='')
    r=post('rate',id=tid,scores=[2,5],note='学生意见')['tasks'][0]
    assert 'feedback' not in r and r['groups']['学生']=={'n':1,'means':[2,5]}
    assert r['groups']['教师']['means']==[4,3]
    post('logout')
    post('login',name='a',password=pw)
    assert len(post('finish',id=tid)['tasks'][0]['feedback'])==2
    post('rate',409,id=tid,scores=[4,4],note='')
    print('benchmark passed')
    from openpyxl import Workbook
    from io import BytesIO
    book=Workbook()
    for row in [['答案','题目'],['甲','A'],['乙','B'],['乙','B'],[None,'C']]:
        book.active.append(row)
    buf=BytesIO()
    book.save(buf)
    def bulk(op,expected=200,**kw):
        return post(op,expected,files={'0':SimpleUploadedFile('test.xlsx',buf.getvalue())},
            k=3,variant=1,name='测验',source='教研组',scope='团队共享',mapping=[1,0],**kw)
    result=bulk('preview')['preview']
    assert len(result['issues'])==2 and result['accepted'][0]==[2,['A','甲']]
    batch=bulk('import',digest=result['digest'])
    bulk('import',409,digest=result['digest'])
    samples=[x for x in batch['samples'] if x['name']=='测验']
    assert len(samples)==2
    post('approve',403,refs=refs(samples[0]),note='')
    post('logout')
    post('login',name='b',password=pw)
    reviewed=post('approve',refs=sum(map(refs,samples),[]),note='')
    ready=[x for x in reviewed['samples'] if x['name']=='测验']
    ds=post('publish',refs=sum(map(refs,ready),[]),version='v1.0')['sets'][0]
    assert {x['问题']:x['标准答案'] for x in ds['rows']}=={'A':'甲','B':'乙'}
    revised=post('revise',base=ds['id'],version='v2.0',keep=[0],note='移出一条')['sets'][0]
    assert revised['n']==1 and revised['removed']==1
    post('revise',409,base=ds['id'],version='v2.0',keep=[1])
    restored=post('revise',base=ds['id'],version='v3.0')['sets'][0]
    assert restored['rows']==ds['rows'] and restored['base']=='v1.0'
    y=c.get('/api/state').json()['sources'][0]
    z=post('build',refs=refs(y),k=3,variant=1,status=1,name='测验')['samples'][0]
    z=post('submit',refs=refs(z),position='追加记录',values=['C','丙'])['samples'][0]
    post('logout')
    post('login',name='a',password=pw)
    z=post('approve',refs=refs(z),note='')['samples'][0]
    updated=post('publish',refs=refs(z),base=restored['id'],version='v4.0',note='新增C')['sets']
    assert updated[0]['n']==3 and updated[0]['added']==1
    assert next(x for x in updated if x['id']==ds['id'])['rows']==ds['rows']
    post('logout')
    post('login',name='b',password=pw)
    check_data=post('diagnose',mode='quality',id=ds['id'])['preview']
    assert check_data['metrics']['未触发规则']==2
    assert post('diagnose',mode='search',query='A',id=ds['id'])['preview']['detail'][0][2].startswith('A')
    def predictions(miss):
        rows=['样本编号,预测结果']
        for i,row in enumerate(ds['rows'],1):
            value='错' if miss else row['标准答案']
            rows.append(str(ds['id'])+'-'+str(i)+','+value)
        return SimpleUploadedFile('pred.csv','\n'.join(rows).encode())
    result2=post('diagnose',mode='model',id=ds['id'],column='标准答案',model='A',other='B',files={'0':predictions(True),'1':predictions(False)})['preview']
    assert result2['metrics']['匹配率变化（百分点）']==100
    post('diagnose',400,mode='model',id=restored['id'],column='标准答案',model='A',files={'0':predictions(True)})
    post('logout')
    post('login',name='c',password=pw)
    bulk('import',403,digest=result['digest'])
    post('campaign',403)
    post('logout')
    post('login',name='a',password=pw)
    post('account',name='d',role='学生',password=pw)
    cid=post('campaign',students=['c'],name='教案',type='课程与教学材料',instruction='提交课程目标')['result']
    post('logout')
    assert not post('login',name='d',password=pw)['campaigns']
    post('contribute',403,id=cid)
    post('logout')
    post('login',name='c',password=pw)
    data=dict(id=cid,name='教案1',src='课程组',scope='项目内使用',text='初稿',rev=0)
    w=post('contribute',files={'0':SimpleUploadedFile('x.txt',b'lesson')},**data)['campaigns'][0]['work'][0]
    post('contribute',409,**data)
    post('logout')
    post('login',name='a',password=pw)
    post('endCampaign',400,id=cid)
    post('returnWork',id=cid,work=w['id'],rev=w['rev'],note='补充')
    post('logout')
    post('login',name='c',password=pw)
    data.update(text='修订稿',rev=2)
    w=post('contribute',**data)['campaigns'][0]['work'][0]
    post('acceptWork',403,id=cid)
    post('logout')
    post('login',name='a',password=pw)
    source=post('acceptWork',id=cid,work=w['id'],rev=w['rev'],note='通过')['sources'][0]
    assert source['description']=='修订稿' and source['author']=='c'
    assert c.get('/api/file/'+str(source['id'])).content==b'lesson'
    post('endCampaign',id=cid)
    print('crowd passed')
    print('diagnostics and revisions passed')
    print('xlsx workflow passed')
    print(len(pending),'templates passed')
    app.connection.close()
    assert c.get('/api/state').json()['reports']
    app.connection.close()
    print('workflow passed')

