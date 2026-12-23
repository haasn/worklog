import os
import tempfile

os.environ['WORKLOG_WRITABLE'] = tempfile.gettempdir()
