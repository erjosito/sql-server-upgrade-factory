#!/bin/sh
exec gunicorn --bind=0.0.0.0:8000 --workers=1 --threads=8 --timeout=240 'app:create_app()'
