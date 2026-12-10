"""
Project.S — /api/archive : 링크를 주고받은 사람끼리(같은 '그룹') 아카이브 기록을 함께 보는 저장소.

  GET  /api/archive?room=abc123          → {"records": [...]}  그 그룹의 기록 전부
  POST /api/archive  {"room":..., "record":{...}}  → 그 그룹에 기록 하나 추가

기록은 Vercel에 연결한 Upstash Redis(무료)에 저장한다. 연결하면 Vercel이 환경변수
KV_REST_API_URL / KV_REST_API_TOKEN (또는 UPSTASH_REDIS_REST_URL / UPSTASH_REDIS_REST_TOKEN)을
자동으로 넣어준다. 아직 연결 전이면 503을 돌려주고, 브라우저는 '링크 안에 담은 기록'만으로 보여준다.
"""
import json
import os
import re
import urllib.request
from http.server import BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

ROOM_RE = re.compile(r'^[a-z0-9]{6,16}$')
MAX_PER_ROOM = 1000
STR_LIMITS = {'id': 24, 'nickname': 40, 'heroName': 40, 'heroSeries': 60, 'heroColor': 20,
              'freeText': 600, 'aiOneLiner': 300, 'aiExplanation': 1200, 'aiIdentity': 1200}


def kv():
    url = os.environ.get('KV_REST_API_URL') or os.environ.get('UPSTASH_REDIS_REST_URL')
    tok = os.environ.get('KV_REST_API_TOKEN') or os.environ.get('UPSTASH_REDIS_REST_TOKEN')
    return (url.rstrip('/'), tok) if url and tok else (None, None)


def redis(cmd):
    url, tok = kv()
    req = urllib.request.Request(url, data=json.dumps(cmd).encode(), method='POST',
                                 headers={'Authorization': 'Bearer ' + tok, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=8) as r:
        return json.loads(r.read().decode()).get('result')


def clean(rec):
    if not isinstance(rec, dict):
        return None
    out = {}
    for k, n in STR_LIMITS.items():
        v = rec.get(k)
        if isinstance(v, str) and v.strip():
            out[k] = v.strip()[:n]
    for k in ('userKeywords', 'matchedKeywords'):
        v = rec.get(k)
        if isinstance(v, list):
            out[k] = [str(x)[:20] for x in v if isinstance(x, (str, int))][:30]
    ts = rec.get('ts')
    out['ts'] = int(ts) if isinstance(ts, (int, float)) else 0
    sim = rec.get('similarity')
    if isinstance(sim, (int, float)) and 0 <= sim <= 100:
        out['similarity'] = int(sim)
    if rec.get('aiFallback') is True:
        out['aiFallback'] = True
    if not out.get('id') or not out.get('heroName'):
        return None
    return out


class handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        room = (parse_qs(urlparse(self.path).query).get('room') or [''])[0]
        if not ROOM_RE.match(room):
            return self._send(400, {'error': 'bad room'})
        if not kv()[0]:
            return self._send(503, {'error': 'storage not connected'})
        try:
            items = redis(['LRANGE', 'room:' + room, '0', '-1']) or []
            recs = []
            for s in items:
                try:
                    recs.append(json.loads(s))
                except Exception:
                    pass
            return self._send(200, {'records': recs})
        except Exception as e:
            return self._send(502, {'error': 'storage error'})

    def do_POST(self):
        try:
            n = int(self.headers.get('Content-Length') or 0)
            if n > 20000:
                return self._send(413, {'error': 'too large'})
            data = json.loads(self.rfile.read(n).decode() or '{}')
        except Exception:
            return self._send(400, {'error': 'bad json'})
        room = str(data.get('room') or '')
        rec = clean(data.get('record'))
        if not ROOM_RE.match(room) or not rec:
            return self._send(400, {'error': 'bad request'})
        if not kv()[0]:
            return self._send(503, {'error': 'storage not connected'})
        try:
            key = 'room:' + room
            redis(['RPUSH', key, json.dumps(rec, ensure_ascii=False)])
            redis(['LTRIM', key, str(-MAX_PER_ROOM), '-1'])
            return self._send(200, {'ok': True})
        except Exception:
            return self._send(502, {'error': 'storage error'})
