"""Passwords, sessions, CSRF, device keys and roles."""
import hashlib
import hmac
import secrets
import time

ROLES = {"viewer": 1, "operator": 2, "admin": 3}
SESSION_HOURS = 12
MAX_FAILED = 8
LOCK_SECONDS = 300
MIN_PASSWORD = 12
KEY_PREFIX = "aedk_"


def hash_password(pw, n=2 ** 14):
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=n, r=8, p=1, dklen=32)
    return "scrypt$%d$%s$%s" % (n, salt.hex(), h.hex())


def check_password(pw, stored):
    try:
        scheme, n, salt, h = stored.split("$")
        if scheme != "scrypt":
            return False
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=int(n), r=8, p=1, dklen=32)
        return hmac.compare_digest(calc.hex(), h)
    except (ValueError, TypeError):
        return False


def password_problem(pw):
    if len(pw or "") < MIN_PASSWORD:
        return "The password needs at least %d characters." % MIN_PASSWORD
    return ""


def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()


def new_token(prefix=""):
    return prefix + secrets.token_urlsafe(32)


def has_role(user_role, needed):
    return ROLES.get(user_role, 0) >= ROLES[needed]


# ---- user sessions ----
def login(db, email, password, ip, now=None):
    """Returns (token, csrf, user_row) or (None, reason, None). Wrong passwords lock the account for 5 minutes."""
    now = now or time.time()
    u = db.one("SELECT * FROM users WHERE email=? AND active=1", (email.strip().lower(),))
    if u is None:
        hash_password("x", 2 ** 10)           # similar time whether or not the account exists
        return None, "Wrong e-mail or password.", None
    if u["locked_until"] > now:
        return None, "Too many wrong passwords. Try again in a few minutes.", None
    if not check_password(password, u["password_hash"]):
        failed = u["failed"] + 1
        locked = now + LOCK_SECONDS if failed >= MAX_FAILED else 0
        db.run("UPDATE users SET failed=?, locked_until=? WHERE id=?", (0 if locked else failed, locked, u["id"]))
        return None, "Wrong e-mail or password.", None
    token, csrf = new_token(), new_token()
    db.run("INSERT INTO sessions(token_hash,user_id,csrf,created_at,expires_at,ip) VALUES(?,?,?,?,?,?)",
           (sha(token), u["id"], csrf, now, now + SESSION_HOURS * 3600, ip))
    db.run("UPDATE users SET failed=0, locked_until=0, last_login=? WHERE id=?", (now, u["id"]))
    return token, csrf, u


def session_user(db, token, now=None):
    """(user_row, csrf) for a valid session token, else (None, None)."""
    if not token:
        return None, None
    now = now or time.time()
    r = db.one("SELECT s.csrf, s.expires_at, u.* FROM sessions s JOIN users u ON u.id=s.user_id "
               "WHERE s.token_hash=? AND u.active=1", (sha(token),))
    if r is None or r["expires_at"] < now:
        return None, None
    return r, r["csrf"]


def logout(db, token):
    db.run("DELETE FROM sessions WHERE token_hash=?", (sha(token),))


def purge_sessions(db, now=None):
    db.run("DELETE FROM sessions WHERE expires_at<?", (now or time.time(),))


# ---- device keys: only the hash is stored ----
def new_device_key():
    key = new_token(KEY_PREFIX)
    return key, sha(key), key[:10]


def device_for_key(db, key):
    if not key or not key.startswith(KEY_PREFIX):
        return None
    return db.one("SELECT * FROM devices WHERE key_hash=? AND revoked_at IS NULL", (sha(key),))
