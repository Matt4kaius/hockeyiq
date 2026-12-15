"""SQLite account, organization, and device state."""
import hashlib
import hmac
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager

ROLES = ('owner', 'organizer', 'coach', 'scorekeeper', 'viewer')
SESSION_AGE = 7 * 86400
OFFLINE_AGE = 8 * 3600

SCHEMA = """
CREATE TABLE IF NOT EXISTS organizations (
 id TEXT PRIMARY KEY, name TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
 data TEXT NOT NULL DEFAULT '{"teams":[]}', stripe_customer TEXT UNIQUE,
 stripe_subscription TEXT UNIQUE, paid INTEGER NOT NULL DEFAULT 0,
 risk_hold INTEGER NOT NULL DEFAULT 0, paid_until INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS users (
 id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, password TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS members (
 org TEXT NOT NULL REFERENCES organizations(id), user TEXT NOT NULL REFERENCES users(id),
 role TEXT NOT NULL, PRIMARY KEY(org,user)
);
CREATE TABLE IF NOT EXISTS devices (
 id TEXT PRIMARY KEY, org TEXT NOT NULL, user TEXT NOT NULL, label TEXT NOT NULL,
 status TEXT NOT NULL, created INTEGER NOT NULL,
 FOREIGN KEY(org,user) REFERENCES members(org,user)
);
CREATE TABLE IF NOT EXISTS sessions (
 hash TEXT PRIMARY KEY, device TEXT NOT NULL REFERENCES devices(id), expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS invitations (
 hash TEXT PRIMARY KEY, org TEXT NOT NULL REFERENCES organizations(id),
 email TEXT NOT NULL, role TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS login_limits (key TEXT PRIMARY KEY, bucket INTEGER, attempts INTEGER);
CREATE TABLE IF NOT EXISTS stripe_events (id TEXT PRIMARY KEY, processed INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS billing_attempts (org TEXT PRIMARY KEY REFERENCES organizations(id), token TEXT NOT NULL, created INTEGER NOT NULL);
"""


class Problem(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message


def now():
    return int(time.time())


def token():
    return secrets.token_urlsafe(32)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(value, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + ':' + hashlib.pbkdf2_hmac('sha256', value.encode(), bytes.fromhex(salt), 600_000).hex()


def email(value):
    value = value.strip().lower()
    if len(value) > 254 or value.count('@') != 1 or any(c.isspace() for c in value) or not all(value.split('@')):
        raise Problem(400, 'Enter a valid email address.')
    return value


def register(db, address, password):
    if not 12 <= len(password) <= 128:
        raise Problem(400, 'Use a password between 12 and 128 characters.')
    user = token()
    try:
        db.execute('INSERT INTO users VALUES (?,?,?)', (user, address, password_hash(password)))
    except sqlite3.IntegrityError as error:
        raise Problem(409, 'An account already exists. Sign in with your invitation code.') from error
    return user


def check_password(db, address, value):
    row = db.execute('SELECT * FROM users WHERE email=?', (address,)).fetchone()
    if len(value) > 128:
        return None
    saved = row['password'] if row else '0' * 32 + ':' + '0' * 64
    if hmac.compare_digest(password_hash(value, saved.split(':')[0]), saved) and row:
        return row['id']
    return None


@contextmanager
def database(path, write=False):
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys=ON')
    try:
        with db:
            if write:
                db.execute('BEGIN IMMEDIATE')
            yield db
    finally:
        db.close()


def setup(path):
    with database(path) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.executescript(SCHEMA)


def create_org(db, name, address, password, imported=None):
    org = token()
    user = register(db, address, password)
    db.execute('INSERT INTO organizations(id,name,data) VALUES(?,?,?)',
               (org, name, json.dumps(imported or {'teams': []})))
    db.execute('INSERT INTO members VALUES(?,?,?)', (org, user, 'owner'))
    code = token()
    db.execute('INSERT INTO invitations VALUES(?,?,?,?,?)',
               (digest(code), org, address, 'owner', now() + 86400))
    return code


def session(db, cookie):
    if not cookie or len(cookie) != 43:
        return None
    return db.execute("""
        SELECT devices.*, members.role, users.email, organizations.name, sessions.expires,
          organizations.paid, organizations.paid_until, organizations.risk_hold, organizations.stripe_customer
        FROM sessions JOIN devices ON devices.id=sessions.device
        JOIN members ON devices.org=members.org AND devices.user=members.user
        JOIN users ON devices.user=users.id JOIN organizations ON devices.org=organizations.id
        WHERE sessions.hash=? AND sessions.expires>? AND devices.status!='revoked'
    """, (digest(cookie), now())).fetchone()


def public_session(row):
    return {'org': row['org'], 'name': row['name'], 'email': row['email'], 'role': row['role'],
            'device': row['id'], 'status': row['status'],
            'paid': bool(row['paid'] and not row['risk_hold'] and row['paid_until'] > now()),
            'billingHold': bool(row['risk_hold']), 'billingCustomer': bool(row['stripe_customer']),
            'offlineUntil': min(row['expires'], now() + OFFLINE_AGE) * 1000}


def throttle(db, keys):
    bucket = now() // 900
    limited = False
    for key, limit in keys:
        row = db.execute("""
            INSERT INTO login_limits VALUES(?,?,1)
            ON CONFLICT(key) DO UPDATE SET attempts=CASE WHEN bucket=excluded.bucket
              THEN attempts+1 ELSE 1 END, bucket=excluded.bucket RETURNING attempts
        """, (digest(key), bucket)).fetchone()
        limited |= row['attempts'] > limit
    db.execute('DELETE FROM login_limits WHERE bucket<?', (bucket - 1,))
    return limited


def authenticate(db, body, browser_cookies, limit):
    address = email(body['email'])
    invitation = body.get('code', '').strip()
    password = body['password']
    label = body.get('label', '').strip() or 'Browser'
    if len(invitation) > 100 or len(label) > 80 or len(password) > 128:
        raise Problem(400, 'Check the sign-in form.')
    user = check_password(db, address, password)
    if invitation:
        invite = db.execute('SELECT * FROM invitations WHERE hash=? AND email=? AND expires>?',
                            (digest(invitation), address, now())).fetchone()
        if not invite:
            raise Problem(403, 'Invitation is invalid or expired.')
        existing = db.execute('SELECT id FROM users WHERE email=?', (address,)).fetchone()
        if not user and existing:
            raise Problem(401, 'Email or password is incorrect.')
        if not user:
            user = register(db, address, password)
        org = invite['org']
        db.execute('INSERT OR IGNORE INTO members VALUES(?,?,?)', (org, user, invite['role']))
        db.execute('DELETE FROM invitations WHERE hash=?', (digest(invitation),))
        member = db.execute('SELECT role FROM members WHERE org=? AND user=?', (org, user)).fetchone()
        first_owner = member['role'] == 'owner' and not db.execute(
            "SELECT 1 FROM devices WHERE org=? AND user=? AND status='approved'", (org, user)).fetchone()
    else:
        if not user:
            raise Problem(401, 'Email or password is incorrect.')
        memberships = db.execute('SELECT org FROM members WHERE user=? ORDER BY org', (user,)).fetchall()
        requested = body.get('org', '')
        if len(memberships) > 1 and not requested:
            orgs = db.execute('SELECT o.id,o.name FROM organizations o JOIN members m ON o.id=m.org WHERE m.user=? ORDER BY o.name', (user,)).fetchall()
            return {'organizations': [dict(row) for row in orgs]}, None, None
        org = requested or (memberships[0]['org'] if memberships else '')
        if not any(m['org'] == org for m in memberships):
            raise Problem(403, 'Organization membership is required.')
        first_owner = False
    device_cookie = browser_cookies.get(org, browser_cookies.get('', ''))
    device = db.execute("SELECT id FROM devices WHERE id=? AND org=? AND user=? AND status!='revoked'",
                        (device_cookie, org, user)).fetchone() if device_cookie else None
    if device:
        device = device['id']
    else:
        count = db.execute("SELECT count(*) FROM devices WHERE org=? AND user=? AND status IN ('pending','approved')",
                           (org, user)).fetchone()[0]
        if count >= limit:
            raise Problem(403, 'Device limit reached. Ask an organization owner to revoke an old browser.')
        device = token()
        db.execute('INSERT INTO devices VALUES(?,?,?,?,?,?)',
                   (device, org, user, label, 'approved' if first_owner else 'pending', now()))
    raw = token()
    db.execute('DELETE FROM sessions WHERE expires<=?', (now(),))
    db.execute('INSERT INTO sessions VALUES(?,?,?)', (digest(raw), device, now() + SESSION_AGE))
    return public_session(session(db, raw)), raw, device
