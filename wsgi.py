import sys
import os
from time import perf_counter

# v2 lives in v2/; add it to sys.path so `from db import ...` etc. resolve
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), 'v2'))

started = perf_counter()
from app import create_app

imported = perf_counter()
app = create_app(web_only=True)
app.logger.info('WSGI startup imports_ms=%.1f create_app_ms=%.1f',
                (imported - started) * 1000, (perf_counter() - imported) * 1000)

if __name__ == '__main__':
    app.run()
