"""HockeyIQ WSGI application and local development server."""
from datetime import datetime, timezone
from http.cookies import SimpleCookie, CookieError
from pathlib import Path
from urllib.parse import urlsplit
from wsgiref.simple_server import make_server
from http import HTTPStatus
import argparse
from getpass import getpass
import json
import os
import re
import sqlite3
import sys
import threading
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer

import accounts
from accounts import Problem
import billing
import domain
import ocr

ROOT = Path(__file__).resolve().parent
DB = Path(os.environ.get('HOCKEYIQ_DB', ROOT / 'hockeyiq.sqlite3'))
ORIGIN = os.environ.get('HOCKEYIQ_ORIGIN', 'http://127.0.0.1:8765').rstrip('/')
HOST = urlsplit(ORIGIN).netloc
SECURE = ORIGIN.startswith('https://')
DEVICE_LIMIT = int(os.environ.get('HOCKEYIQ_DEVICE_LIMIT', '4'))
OCR_SLOTS = threading.BoundedSemaphore(1)
STATIC = {
    '/': ('index.html','text/html'), '/app.js': ('app.js','text/javascript'),
    '/print.js': ('print.js','text/javascript'), '/vendor/jspdf.js': ('vendor/jspdf.js','text/javascript'),
    '/access.js': ('access.js','text/javascript'), '/style.css': ('style.css','text/css'),
    '/sw.js': ('sw.js','text/javascript'), '/manifest.webmanifest': ('manifest.webmanifest','application/manifest+json'),
    '/icon-192.png': ('icon-192.png','image/png'), '/icon-512.png': ('icon-512.png','image/png')
}
CSP = "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"


def cookie_header(name, value, duration):
    secure = '; Secure' if SECURE else ''
    return ('Set-Cookie', f'{name}={value}; Path=/; HttpOnly; SameSite=Lax; Max-Age={duration}{secure}')


def read_body(env, maximum):
    length = int(env.get('CONTENT_LENGTH') or 0)
    if not 0 < length <= maximum:
        raise Problem(413, 'Request exceeds the allowed size.')
    raw = env['wsgi.input'].read(length)
    if len(raw) != length:
        raise Problem(400, 'Request body was incomplete.')
    return raw


def require_role(actor, allowed):
    if actor['role'] not in allowed:
        raise Problem(403, 'Your organization role cannot perform this action.')


def administration(db, actor, path, body):
    require_role(actor, ('owner',))
    org = actor['org']
    if path == '/api/admin/invite':
        role = body['role']
        if role not in accounts.ROLES[1:]:
            raise Problem(400, 'Choose an organization role.')
        address = accounts.email(body['email'])
        if db.execute('SELECT 1 FROM members m JOIN users u ON u.id=m.user WHERE m.org=? AND u.email=?',(org,address)).fetchone():
            raise Problem(409, 'This user is already a member.')
        code = accounts.token()
        db.execute('DELETE FROM invitations WHERE org=? AND email=?',(org,address))
        db.execute('INSERT INTO invitations VALUES (?,?,?,?,?)',
                   (accounts.digest(code),org,address,role,accounts.now()+86400))
        return {'code': code}
    if path == '/api/admin/device':
        status = body['status']
        if status not in ('approved','revoked'):
            raise Problem(400, 'Invalid device decision.')
        device = db.execute('SELECT * FROM devices WHERE org=? AND id=?',(org,body['id'])).fetchone()
        if not device or device['status']=='revoked':
            raise Problem(404, 'Device is unavailable.')
        if device['id'] == actor['id']:
            raise Problem(409, 'Use another approved owner browser to revoke this browser.')
        db.execute('UPDATE devices SET status=? WHERE id=?',(status,device['id']))
        if status == 'revoked':
            db.execute('DELETE FROM sessions WHERE device=?',(device['id'],))
        return {'updated': True}
    if path == '/api/admin/role':
        if body['role'] not in accounts.ROLES[1:]:
            raise Problem(400,'Choose an organization role.')
        changed = db.execute("UPDATE members SET role=? WHERE org=? AND user=? AND role!='owner'",
                             (body['role'],org,body['id'])).rowcount
        if not changed:
            raise Problem(404,'Member is unavailable.')
        return {'updated': True}
    raise Problem(404,'Page not found.')


def route(env, headers):
    path, method = env['PATH_INFO'], env['REQUEST_METHOD']
    if env.get('HTTP_HOST') != HOST:
        raise Problem(403,'Unrecognized application host.')
    if method in ('GET','HEAD') and path in STATIC:
        name, mime = STATIC[path]
        return mime, (ROOT/name).read_bytes()
    if path == '/healthz' and method == 'GET':
        with accounts.database(DB) as db:
            db.execute('SELECT 1 FROM organizations LIMIT 1').fetchone()
        return {'ready':True}
    if path == '/api/stripe/webhook' and method == 'POST':
        return billing.webhook(DB,read_body(env,1_000_000),env.get('HTTP_STRIPE_SIGNATURE',''))
    if method not in ('GET','POST','PUT'):
        raise Problem(405,'Method not allowed.')
    if method != 'GET' and env.get('HTTP_ORIGIN') != ORIGIN:
        raise Problem(403,'Open HockeyIQ in this browser to make changes.')
    cookies = SimpleCookie(env.get('HTTP_COOKIE',''))
    sid = cookies['hq_session'].value if 'hq_session' in cookies else ''
    browsers = {name[len('hq_browser_'):]: morsel.value for name,morsel in cookies.items() if name.startswith('hq_browser_')}
    if 'hq_browser' in cookies:
        browsers[''] = cookies['hq_browser'].value
    if path == '/api/signin' and method == 'POST':
        body = json.loads(read_body(env,4096))
        address = accounts.email(body['email'])
        with accounts.database(DB,True) as db:
            limited = accounts.throttle(db, [('ip:'+env.get('REMOTE_ADDR',''),35),('email:'+address,10)])
        if limited:
            raise Problem(429,'Too many attempts. Try again in 15 minutes.')
        with accounts.database(DB, True) as db:
            result, raw, browser = accounts.authenticate(db,body,browsers,DEVICE_LIMIT)
            if raw and sid:
                db.execute('DELETE FROM sessions WHERE hash=?',(accounts.digest(sid),))
        if raw:
            headers.extend([cookie_header('hq_session',raw,accounts.SESSION_AGE),cookie_header('hq_browser_'+result['org'],browser,365*86400)])
        return result
    if path == '/api/signout' and method == 'POST':
        with accounts.database(DB,True) as db:
            db.execute('DELETE FROM sessions WHERE hash=?',(accounts.digest(sid),))
        headers.append(cookie_header('hq_session','',0))
        return {'signedOut':True}

    with accounts.database(DB, method != 'GET' and path not in ('/api/ocr','/api/checkout','/api/portal')) as db:
        actor = accounts.session(db,sid)
        if not actor:
            raise Problem(401,'Sign in to open your organization.')
        if path == '/api/session' and method == 'GET':
            return accounts.public_session(actor)
        if actor['status'] != 'approved':
            raise Problem(403,'This browser is awaiting device approval.')
        if path == '/api/workspace' and method in ('GET','PUT'):
            row = db.execute('SELECT revision,data FROM organizations WHERE id=?',(actor['org'],)).fetchone()
            old = json.loads(row['data'])
            if method == 'GET':
                return {'revision':row['revision'],'data':domain.visible_workspace(old,actor['role']),'session':accounts.public_session(actor)}
            require_role(actor,accounts.ROLES[:-1])
            body = json.loads(read_body(env,25_000_000))
            if body['org'] != actor['org'] or body['device'] != actor['id']:
                raise Problem(403,'These edits belong to a different session.')
            if type(body['revision']) is not int or body['revision'] != row['revision']:
                raise Problem(409,'The workspace changed in another browser. Review your edits before retrying.')
            domain.restore_hidden_notes(old,body['data'],actor['role'])
            data = domain.validate(old,body['data'],actor['role'],actor['email'],datetime.now(timezone.utc).isoformat())
            db.execute('UPDATE organizations SET data=?,revision=revision+1 WHERE id=?',(json.dumps(data),actor['org']))
            return {'revision':row['revision']+1,'data':domain.visible_workspace(data,actor['role']),'session':accounts.public_session(actor)}
        if path == '/api/admin' and method == 'GET':
            require_role(actor,('owner',))
            members = db.execute('SELECT m.user AS id,m.role,u.email FROM members m JOIN users u ON u.id=m.user WHERE org=? ORDER BY u.email',(actor['org'],))
            devices = db.execute("SELECT d.id,d.label,d.status,u.email FROM devices d JOIN users u ON u.id=d.user WHERE org=? AND status!='revoked' ORDER BY d.created DESC",(actor['org'],))
            return {'members':[dict(m) for m in members], 'devices':[dict(d) for d in devices]}
        if path.startswith('/api/admin/') and method=='POST':
            return administration(db,actor,path,json.loads(read_body(env,4096)))
        if path == '/api/ocr' and method == 'POST':
            require_role(actor,accounts.ROLES[:-1])
            dev_ocr = not SECURE and ORIGIN == 'http://127.0.0.1:8765' and os.environ.get('HOCKEYIQ_DEV_OCR') == '1'
            if not accounts.public_session(actor)['paid'] and not dev_ocr:
                raise Problem(402,'Automatic OCR requires an active paid organization plan.')
            if not OCR_SLOTS.acquire(blocking=False):
                raise Problem(429,'Another score sheet is being read. Try again shortly.')
            try:
                return {'text':ocr.transcribe(json.loads(read_body(env,7_100_000))['url'])}
            finally:
                OCR_SLOTS.release()
        if path in ('/api/checkout','/api/portal') and method == 'POST':
            require_role(actor,('owner',))
            return billing.checkout(DB,actor,ORIGIN,path=='/api/portal')
    raise Problem(404,'Page not found.')


def application(env, start_response):
    headers = [('Cache-Control','no-store'),('X-Content-Type-Options','nosniff'),
               ('Referrer-Policy','same-origin'),('Content-Security-Policy',CSP)]
    if SECURE:
        headers.append(('Strict-Transport-Security','max-age=31536000'))
    code = 200
    try:
        result = route(env,headers)
    except Problem as error:
        code, result = error.code, {'error':error.message}
    except (ValueError, TypeError, KeyError, AttributeError, CookieError):
        code, result = 400, {'error':'Invalid request.'}
    except Exception as error:
        print('Request failed:', type(error).__name__, file=sys.stderr)
        code, result = 500, {'error':'The server could not complete your request.'}
    mime, content = result if isinstance(result,tuple) else ('application/json',json.dumps(result).encode())
    headers.extend([('Content-Type',mime+'; charset=utf-8' if not mime.startswith('image/') else mime),
                    ('Content-Length',str(len(content)))])
    start_response(f'{code} {HTTPStatus(code).phrase}',headers)
    return [b'' if env['REQUEST_METHOD']=='HEAD' else content]


class LocalServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


def main():
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest='command')
    init = commands.add_parser('create-org', help='Provision an organization and its first owner')
    init.add_argument('name')
    init.add_argument('email')
    init.add_argument('--import-legacy',action='store_true')
    recovery = commands.add_parser('recover-owner',help='Revoke owner sessions and issue a new first-device code')
    recovery.add_argument('email')
    recovery.add_argument('organization')
    args = parser.parse_args()
    accounts.setup(DB)
    if args.command == 'create-org':
        password = getpass('Owner password: ')
        with accounts.database(DB,True) as db:
            legacy = None
            if args.import_legacy:
                row = db.execute('SELECT data FROM workspace WHERE id=1').fetchone()
                if row:
                    legacy = json.loads(row['data'])
            code = accounts.create_org(db,args.name,accounts.email(args.email),password,legacy)
        print('First sign-in code (expires in 24 hours):',code)
    elif args.command == 'recover-owner':
        password = getpass('New owner password: ')
        if not 12 <= len(password) <= 128:
            parser.error('Use a password between 12 and 128 characters.')
        with accounts.database(DB,True) as db:
            row = db.execute("SELECT m.org,m.user FROM members m JOIN users u ON u.id=m.user JOIN organizations o ON o.id=m.org WHERE m.role='owner' AND u.email=? AND o.name=?",(accounts.email(args.email),args.organization)).fetchone()
            if not row:
                parser.error('Owner or organization was not found.')
            db.execute('UPDATE users SET password=? WHERE id=?',(accounts.password_hash(password),row['user']))
            db.execute('UPDATE devices SET status=? WHERE user=?',('revoked',row['user']))
            db.execute('DELETE FROM sessions WHERE device IN (SELECT id FROM devices WHERE user=?)',(row['user'],))
            db.execute('DELETE FROM invitations WHERE org=? AND email=?',(row['org'],accounts.email(args.email)))
            code = accounts.token()
            db.execute('INSERT INTO invitations VALUES(?,?,?,?,?)',(accounts.digest(code),row['org'],accounts.email(args.email),'owner',accounts.now()+86400))
        print('First sign-in code (expires in 24 hours):',code)
    else:
        print('HockeyIQ is running at http://127.0.0.1:8765',flush=True)
        with make_server('127.0.0.1',8765,application,server_class=LocalServer) as server:
            server.serve_forever()


if __name__ == '__main__':
    main()
