import os, tempfile,subprocess,threading
with tempfile.TemporaryDirectory() as tmp:
    os.environ['EDUDATA_DIR']=tmp
    import app
    app.init()
    from django.core.wsgi import get_wsgi_application
    from waitress import create_server
    s=create_server(get_wsgi_application(),host='127.0.0.1',port=1798)
    threading.Thread(target=s.run,daemon=True).start()
    app.connection.close()
    subprocess.run(['node','browser.cjs'],check=True)
    s.close()
    app.connection.close()


