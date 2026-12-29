import os
import webbrowser
from pathlib import Path

if __name__ == '__main__':
    os.chdir(Path(__file__).resolve().parent)
    os.environ['EDUDATA_DIR'] = 'data'
    import app
    from django.core.wsgi import get_wsgi_application
    from waitress import create_server
    app.init()
    server = create_server(get_wsgi_application(), host='127.0.0.1', port=1797,
                           max_request_body_size=64 * 1024**2)
    url = 'http://127.0.0.1:1797/'
    print('EduCap  ' + url + '  |  Ctrl+C to stop', flush=True)
    webbrowser.open(url)
    server.run()
