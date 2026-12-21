"""
Users — every iCloud account belongs to the DSM user who added it.

Nobody sees or touches another user's accounts, administrators included:
api.cgi checks every request that names an account, the account list,
status, logs and notifications only show the user's own. Settings that
apply to the whole package (log level, log retention) are for
administrators.

Target folders are checked against the user's own DSM permissions: the
package writes as its own user, which may write where the requesting user
may not.
"""
import grp
import json
import logging
import os
import re
import urllib.parse

import config_manager

LOGGER = logging.getLogger("users")


def current():
    """The DSM user of this request (set by api.cgi after authenticate.cgi)."""
    return os.environ.get("ICS_DSM_USER", "")


def is_admin(user):
    try:
        return bool(user) and user in grp.getgrnam("administrators").gr_mem
    except KeyError:
        return False


def owner(account):
    return (account or {}).get("owner") or ""


def owns(user, account_id):
    acc = config_manager.get_account(account_id)
    return bool(acc and user and owner(acc) == user)


def accounts_of(user):
    """The user's accounts. Accounts from before owners existed go to the
    DSM user saved with them (the one who set the photo target), otherwise
    to the first administrator who opens the app."""
    out = []
    for acc in config_manager.get_accounts():
        own = owner(acc)
        if not own:
            own = acc.get("dsm_user") or (user if is_admin(user) else "")
            if own:
                config_manager.update_account(acc["id"], {"owner": own})
                LOGGER.info("Account %s now belongs to DSM user %s", acc["id"], own)
        if own and own == user:
            out.append(acc)
    return out


# --- target folders: may this user write there? ---

def _filestation_path(path, user):
    """/volume1/share/x -> /share/x, the user's own home -> /home/x."""
    m = re.match(r"^/volume[^/]+/homes/([^/]+)(/.*)?$", path)
    if m and m.group(1) == user:
        return "/home" + (m.group(2) or "")
    return re.sub(r"^/volume[^/]+", "", path) or "/"


def can_write(path, user=None):
    """True/False from DSM's File Station with the requesting user's own
    session (it knows shares, ACLs and group rights); None if DSM could not
    be asked. A folder that does not exist yet is judged by the nearest
    existing parent (File Station looks; the package user may not see
    into the user's home)."""
    import requests
    import urllib3
    urllib3.disable_warnings()  # local DSM, its own certificate
    user = user or current()
    path = os.path.normpath(path)
    chain = []
    while path not in ("/", "") and len(chain) < 40:
        chain.append(_filestation_path(path, user))
        path = os.path.dirname(path)
    chain = [p for p in chain if p not in ("", "/")]
    token = urllib.parse.unquote(os.environ.get("HTTP_X_SYNO_TOKEN", ""))
    if not token:
        q = urllib.parse.parse_qs(os.environ.get("QUERY_STRING", ""))
        token = (q.get("SynoToken") or [""])[0]
    cookie = os.environ.get("HTTP_COOKIE", "")
    if not cookie:
        return None
    # The same nginx port the browser used reaches DSM's WebAPI locally
    scheme = "https" if os.environ.get("HTTPS", "").lower() == "on" else "http"
    port = os.environ.get("SERVER_PORT") or ("5001" if scheme == "https" else "5000")
    headers = {"Cookie": cookie, "X-SYNO-TOKEN": token}
    if os.environ.get("HTTP_HOST"):
        headers["Host"] = os.environ["HTTP_HOST"]
    data = {"api": "SYNO.FileStation.List", "version": "2", "method": "getinfo",
            "path": json.dumps(chain), "additional": json.dumps(["perm"])}
    for base in ("%s://127.0.0.1:%s" % (scheme, port), "http://127.0.0.1:5000"):
        try:
            r = requests.post(base + "/webapi/entry.cgi", data=data, headers=headers, timeout=10, verify=False)
            info = r.json()
        except Exception:
            continue
        files = (info.get("data") or {}).get("files") or []
        if not info.get("success") or not files:
            continue
        # The deepest level that exists decides; 408 = no such file
        for f in files:
            if f.get("code") == 408:
                continue
            if f.get("code"):
                return False  # not visible to this user at all
            acl = ((f.get("additional") or {}).get("perm") or {}).get("acl") or {}
            return bool(acl.get("write"))
        return False
    return None


def write_allowed(path, user=None):
    """can_write, with "DSM could not be asked" counted as yes for
    administrators only."""
    user = user or current()
    ok = can_write(path, user)
    return ok if ok is not None else is_admin(user)
