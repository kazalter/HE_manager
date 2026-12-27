#!/usr/bin/env python3
"""Client with per-request Ed25519 signing. Keep private key outside Git."""
import base64, hashlib, json, os, subprocess, sys, tempfile, time, urllib.request, urllib.error, uuid
from pathlib import Path
from urllib.parse import urlsplit

BASE=os.environ["DOT_AUDIT_URL"].rstrip("/")
KEY=Path(os.environ.get("DOT_AUDIT_PRIVATE_KEY",str(Path(__file__).with_name("signer.pem"))))
u=urlsplit(BASE)
if u.scheme!="https" or not u.hostname or u.username or u.password or u.path or u.query or u.fragment:
    raise SystemExit("DOT_AUDIT_URL must be an HTTPS origin")
method=sys.argv[1];path=sys.argv[2]
if method not in ("GET","POST") or not path.startswith("/v1/") or path.startswith("//"):
    raise SystemExit("invalid method or route")
body=json.dumps(json.loads(sys.argv[3]),separators=(",",":")).encode() if len(sys.argv)>3 else b""
if method=="GET" and body:raise SystemExit("GET body not supported")
stamp=str(int(time.time()));nonce=uuid.uuid4().hex
message="\n".join((method,path,stamp,nonce,hashlib.sha256(body).hexdigest())).encode()
with tempfile.NamedTemporaryFile() as f:
    f.write(message);f.flush()
    sig=subprocess.run(["openssl","pkeyutl","-sign","-rawin","-inkey",str(KEY),"-in",f.name],check=True,capture_output=True).stdout
headers={"X-Audit-Timestamp":stamp,"X-Audit-Nonce":nonce,"X-Audit-Signature":base64.b64encode(sig).decode(),"Content-Type":"application/json"}
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):return None
opener=urllib.request.build_opener(NoRedirect())
req=urllib.request.Request(BASE+path,data=body if method=="POST" else None,headers=headers,method=method)
try:
    with opener.open(req,timeout=60 if method=="POST" else 25) as r:
        data=r.read(2*1024*1024+1)
        if len(data)>2*1024*1024:raise RuntimeError("response limit exceeded")
        print(data.decode())
except urllib.error.HTTPError as e:
    print("HTTP",e.code,e.read(4096).decode(errors="replace"),file=sys.stderr)
    sys.exit(1)
