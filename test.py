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
    app.connection.close()
    assert c.get('/api/state').json()['reports']
    app.connection.close()
    print('workflow passed')
