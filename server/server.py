#!/usr/bin/env python3
"""Limbus data service.
GET  /elo.json          排行榜分数（公开）
POST /elo               上传分数（需 X-Limbus-Token）
GET  /identities.json   dcorps 人格分类（关键词 / 阵营 / 稀有度），带 12 小时缓存
"""
import json, os, sys, time, datetime, threading, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, HTTPServer
try:
    from http.server import ThreadingHTTPServer
except ImportError:                     # python3.6 没有 ThreadingHTTPServer
    from socketserver import ThreadingMixIn

    class ThreadingHTTPServer(ThreadingMixIn, HTTPServer):
        daemon_threads = True
from urllib.parse import urlparse

DATA = '/srv/limbus/elo.json'
BATTLES = '/srv/limbus/battles.json'
IDENT = '/srv/limbus/identities.json'
# 上传/写操作的令牌。从环境变量读，别硬编码进仓库。
# 启动前设置：export LIMBUS_TOKEN=<你的令牌>（Windows: set LIMBUS_TOKEN=...）
TOKEN = os.environ.get('LIMBUS_TOKEN', '')
IDENT_SRC = 'https://dcorps.cn/api/identities?published_only=true&per_page=200'
IDENT_TTL = 100 * 365 * 24 * 3600   # 默认永不过期：dcorps 的 /api/ 是 Disallow，只在手动触发时更新
STATE_F = '/srv/limbus/state.json'      # 显示页发布的实时状态（控制台读）
PERSONA_F = '/srv/limbus/personas.json' # 显示页发布的人格索引（控制台做自定义对局用）
CMDS_F = '/srv/limbus/cmds.json'        # 控制台 → 显示页 的命令队列
CMD_KEEP = 80
MAX_BODY = 4 * 1024 * 1024
THUMB = '/srv/limbus/thumb'          # 缩略图缓存：/limbus/thumb/<宽>/<原 rel>

_lock = threading.Lock()

def make_thumb(src, dst, w):
    """把 src 缩到宽 w 存成 webp（原图本来就窄就直接用原图）。返回实际该发的文件。"""
    try:
        from PIL import Image
    except ImportError:
        return src
    im = Image.open(src)
    if im.width <= w:
        return src
    h = max(1, int(round(im.height * (float(w) / im.width))))
    if im.mode in ('P', 'LA', 'RGBA'):
        im = im.convert('RGBA')
    else:
        im = im.convert('RGB')
    resample = getattr(Image, 'LANCZOS', None) or getattr(Image, 'ANTIALIAS', 1)
    im = im.resize((w, h), resample)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    tmp = dst + '.tmp'
    im.save(tmp, 'WEBP', quality=82, method=4)
    os.replace(tmp, dst)
    return dst

def add_cors(h):
    h.send_header('Access-Control-Allow-Origin', '*')
    h.send_header('Access-Control-Allow-Methods', 'GET,POST,OPTIONS')
    h.send_header('Access-Control-Allow-Headers', 'content-type,x-limbus-token')
    h.send_header('Access-Control-Max-Age', '86400')

def _read_json(path, default):
    try:
        with open(path, 'rb') as f:
            return json.loads(f.read().decode('utf-8'))
    except Exception:
        return default

def _write_json(path, obj):
    tmp = path + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(obj, f, ensure_ascii=False)
    os.replace(tmp, path)

def cmd_push(obj):
    with _lock:
        cur = _read_json(CMDS_F, {'seq': 0, 'cmds': []})
        seq = int(cur.get('seq') or 0) + 1
        cmds = cur.get('cmds') or []
        payload = obj.get('payload')
        cmds.append({
            'id': seq,
            'ts': int(time.time() * 1000),
            'type': str(obj.get('type') or '')[:40],
            'payload': payload if isinstance(payload, dict) else {},
        })
        if len(cmds) > CMD_KEEP:
            cmds = cmds[-CMD_KEEP:]
        _write_json(CMDS_F, {'seq': seq, 'cmds': cmds})
        return seq

def cmd_since(since):
    with _lock:
        cur = _read_json(CMDS_F, {'seq': 0, 'cmds': []})
        cmds = [c for c in (cur.get('cmds') or []) if int(c.get('id') or 0) > since]
        return {'seq': int(cur.get('seq') or 0), 'cmds': cmds[-40:]}

def fetch_identities():
    items = {}
    page = 1
    while page <= 6:
        url = IDENT_SRC + '&page=' + str(page)
        req = urllib.request.Request(url, headers={'User-Agent': 'limbus-data/1', 'Accept': 'application/json'})
        with urllib.request.urlopen(req, timeout=20) as r:
            o = json.loads(r.read().decode('utf-8'))
        batch = o.get('items') or []
        for it in batch:
            gid = it.get('game_id')
            if not gid:
                continue
            items[str(gid)] = {
                'n': it.get('name') or '',
                'f': it.get('sinner_folder_name') or '',
                'g': it.get('folder_name') or '',
                'k': it.get('skill_keywords') or [],
                't': it.get('traits') or [],
                's': it.get('sinner_id') or 0,
                'r': it.get('rarity') or 0,
                'se': it.get('season_cn') or it.get('season') or '',
            }
        if len(batch) < 200:
            break
        page += 1
    if not items:
        raise RuntimeError('dcorps returned no identities')
    payload = {
        'updated': datetime.datetime.utcnow().isoformat() + 'Z',
        'source': 'dcorps.cn /api/identities',
        'count': len(items),
        'items': items,
    }
    tmp = IDENT + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp, IDENT)
    return payload

def battles_payload():
    try:
        with open(BATTLES, 'rb') as f:
            return f.read()
    except OSError:
        return json.dumps({'updated': '', 'count': 0, 'battles': []}, ensure_ascii=False).encode('utf-8')

def battle_key(b):
    def ids(side):
        out = []
        for x in (side or []):
            out.append(x if isinstance(x, str) else str((x or {}).get('id') or ''))
        return ','.join(sorted(out))
    try:
        return '%s|%s|%s|%s' % (int(b.get('t') or 0), ids(b.get('A')), ids(b.get('B')), b.get('win') or '')
    except Exception:
        return None

def save_battles(incoming, mode='merge'):
    try:
        with open(BATTLES, 'rb') as f:
            cur = json.loads(f.read().decode('utf-8')).get('battles') or []
    except Exception:
        cur = []
    if mode == 'replace':
        out = list(incoming)
    else:
        seen = {}
        out = []
        for b in cur + list(incoming):
            k = battle_key(b)
            if k is None or k in seen:
                continue
            seen[k] = 1
            out.append(b)
    out.sort(key=lambda b: b.get('t') or 0)
    if len(out) > 5000:
        out = out[-5000:]
    payload = {
        'updated': datetime.datetime.utcnow().isoformat() + 'Z',
        'count': len(out),
        'battles': out,
    }
    tmp = BATTLES + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(payload, f, ensure_ascii=False)
    os.replace(tmp, BATTLES)
    return payload

def identities_payload():
    """缓存新鲜就直读；否则刷新一次（失败也不抛，退回旧文件）。"""
    try:
        age = datetime.datetime.utcnow().timestamp() - os.path.getmtime(IDENT)
    except OSError:
        age = IDENT_TTL + 1
    if age > IDENT_TTL:
        with _lock:
            try:
                return json.dumps(fetch_identities(), ensure_ascii=False).encode('utf-8')
            except Exception as e:
                sys.stderr.write('identities refresh failed: %s\n' % e)
    try:
        with open(IDENT, 'rb') as f:
            return f.read()
    except OSError:
        return None

class Handler(BaseHTTPRequestHandler):
    server_version = 'limbus-data/2'
    protocol_version = 'HTTP/1.1'

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'no-store')
        add_cors(self)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _json(self, code, obj):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode('utf-8'))

    def _serve_himg(self, name, w=0):
        """灰机图片缓存：/limbus/himg/<文件名>[?w=200]，路径按 md5 规则推出来。"""
        import hashlib, re as _re, urllib.parse
        if '/' in name or '\\' in name or not _re.match(r'^[^/\\]+\.(png|webp|jpg|ogg)$', name):
            return self._json(400, {'error': 'bad name'})
        h = hashlib.md5(name.encode('utf-8')).hexdigest()
        dst = os.path.join('/srv/limbus/himg', (str(w) + '/' if w else '') + name)
        miss = dst + '.miss'
        if not os.path.isfile(dst) and os.path.isfile(miss):
            try:
                if time.time() - os.path.getmtime(miss) < 30 * 86400:
                    return self._json(404, {'error': 'known missing'})
            except OSError:
                pass
        if not os.path.isfile(dst):
            q = urllib.parse.quote(name)
            if w:
                src = 'https://huiji-thumb.huijistatic.com/limbuscompany/uploads/thumb/%s/%s/%s/%dpx-%s' % (h[0], h[:2], q, w, q)
            else:
                src = 'https://huiji-public.huijistatic.com/limbuscompany/uploads/%s/%s/%s' % (h[0], h[:2], q)
            try:
                req = urllib.request.Request(src, headers={'User-Agent': 'limbus-data/1', 'Accept': 'image/*'})
                with urllib.request.urlopen(req, timeout=25) as r:
                    body = r.read()
                if len(body) < 256:
                    raise RuntimeError('too small')
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                tmp = dst + '.tmp'
                with open(tmp, 'wb') as f:
                    f.write(body)
                os.replace(tmp, dst)
            except Exception as e:
                sys.stderr.write('himg fetch failed %s: %s\n' % (name, e))
                try:
                    os.makedirs(os.path.dirname(dst), exist_ok=True)
                    with open(miss, 'w') as f:
                        f.write(str(time.time()))
                except OSError:
                    pass
                return self._json(404, {'error': 'upstream failed'})
        try:
            with open(dst, 'rb') as f:
                body = f.read()
        except OSError:
            return self._json(404, {'error': 'gone'})
        if name.endswith('.ogg') or name.endswith('.mp3'):
            ctype = 'audio/ogg' if name.endswith('.ogg') else 'audio/mpeg'
        elif name.endswith('.webp'):
            ctype = 'image/webp'
        elif name.endswith('.png'):
            ctype = 'image/png'
        else:
            ctype = 'image/jpeg'
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'public, max-age=2592000')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _serve_icon(self, name):
        """dcorps 的稀有度灯标图标，缓存在本地。"""
        import re as _re
        if not _re.match(r'^rarity[0-9]\.webp$', name):
            return self._json(400, {'error': 'bad name'})
        dst = os.path.join('/srv/limbus/icon', name)
        if not os.path.isfile(dst):
            try:
                req = urllib.request.Request('https://dcorps.cn/images/icons/rarity/' + name,
                                             headers={'User-Agent': 'limbus-data/1', 'Accept': 'image/*'})
                with urllib.request.urlopen(req, timeout=20) as r:
                    body = r.read()
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                tmp = dst + '.tmp'
                with open(tmp, 'wb') as f:
                    f.write(body)
                os.replace(tmp, dst)
            except Exception as e:
                sys.stderr.write('icon fetch failed %s: %s\n' % (name, e))
                return self._json(404, {'error': 'upstream failed'})
        with open(dst, 'rb') as f:
            body = f.read()
        self.send_response(200)
        self.send_header('Content-Type', 'image/webp')
        self.send_header('Cache-Control', 'public, max-age=2592000')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _serve_thumbed(self, dst, rel, w=0):
        """按需缩图（/limbus/thumb/w<宽>/<rel>）+ 带缓存头发出去。"""
        if w:
            th = os.path.join(THUMB, 'w' + str(w), rel)
            if os.path.isfile(th):
                dst = th
            else:
                try:
                    dst = make_thumb(dst, th, w)
                except Exception as e:
                    sys.stderr.write('thumb failed %s w%d: %s\n' % (rel, w, e))
        try:
            with open(dst, 'rb') as f:
                body = f.read()
        except OSError:
            return self._json(404, {'error': 'gone'})
        ctype = 'image/webp' if dst.endswith('.webp') else ('image/png' if dst.endswith('.png') else 'image/jpeg')
        self.send_response(200)
        self.send_header('Content-Type', ctype)
        self.send_header('Cache-Control', 'public, max-age=2592000')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def _serve_img(self, rel, w=0):
        """dcorps 图片缓存：第一次从 dcorps 取，之后一直由我们这边发。"""
        import re
        if not re.match(r'^[a-z0-9_\-/]+/[a-z0-9_\-/]+\.(webp|png|jpg)$', rel):
            return self._json(400, {'error': 'bad path'})
        if rel.startswith('icon/'):        # 灯标图标也走同一套缩略图（原件 76KB，缩完 3KB）
            dst = os.path.join('/srv/limbus/icon', rel[5:])
            if not os.path.isfile(dst):
                return self._json(404, {'error': 'no icon'})
            return self._serve_thumbed(dst, rel, w)
        dst = os.path.join('/srv/limbus/img', rel)
        miss = dst + '.miss'
        if not os.path.isfile(dst) and os.path.isfile(miss):
            try:
                if time.time() - os.path.getmtime(miss) < 7 * 86400:
                    return self._json(404, {'error': 'known missing'})   # 7 天内不再打扰上游
            except OSError:
                pass
        if not os.path.isfile(dst):
            src = 'https://dcorps.cn/images/identities_and_ego/' + rel
            try:
                req = urllib.request.Request(src, headers={'User-Agent': 'limbus-data/1', 'Accept': 'image/*'})
                with urllib.request.urlopen(req, timeout=20) as r:
                    body = r.read()
                if len(body) < 256:
                    raise RuntimeError('too small')
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                tmp = dst + '.tmp'
                with open(tmp, 'wb') as f:
                    f.write(body)
                os.replace(tmp, dst)
            except Exception as e:
                sys.stderr.write('img fetch failed %s: %s\n' % (rel, e))
                if isinstance(e, urllib.error.HTTPError) and e.code in (403, 404, 410):
                    try:      # 只有上游明确说不存在才记「缺失」，超时/断流下次还要再试
                        os.makedirs(os.path.dirname(dst), exist_ok=True)
                        with open(miss, 'w') as f:
                            f.write(str(time.time()))
                    except OSError:
                        pass
                return self._json(404, {'error': 'upstream failed'})
        return self._serve_thumbed(dst, rel, w)

    def do_OPTIONS(self):
        self._send(204, b'')

    def do_GET(self):
        path = urlparse(self.path).path
        if path.startswith('/limbus/'):      # nginx 的 @limbus_app 会把原 URI 原样转过来
            path = path[7:]
        if path in ('/', '/elo.json', '/limbus', '/limbus/', '/limbus/elo.json'):
            try:
                with open(DATA, 'rb') as f:
                    return self._send(200, f.read())
            except OSError:
                return self._json(404, {'error': 'no data'})
        if path.startswith('/thumb/'):
            seg = path[7:].split('/', 1)
            if len(seg) == 2 and seg[0][:1] == 'w' and seg[0][1:].isdigit() and 0 < int(seg[0][1:]) <= 2048:
                return self._serve_img(seg[1], int(seg[0][1:]))
            return self._json(400, {'error': 'bad thumb path'})
        if path.startswith('/img/'):
            return self._serve_img(path[5:])
        if path.startswith('/icon/'):
            return self._serve_icon(path[6:])
        if path.startswith('/himg/'):
            import urllib.parse as _up
            qs = _up.parse_qs(urlparse(self.path).query)
            try:
                w = int((qs.get('w') or ['0'])[0])
            except ValueError:
                w = 0
            return self._serve_himg(_up.unquote(path[6:]), w if 0 < w <= 1024 else 0)
        if path in ('/battles.json', '/limbus/battles.json'):
            return self._send(200, battles_payload())
        if path in ('/cmd.json', '/limbus/cmd.json'):
            import urllib.parse as _up2
            qs2 = _up2.parse_qs(urlparse(self.path).query)
            try:
                since = int((qs2.get('since') or ['0'])[0])
            except ValueError:
                since = 0
            return self._json(200, cmd_since(since))
        if path in ('/state.json', '/limbus/state.json'):
            return self._json(200, _read_json(STATE_F, {}))
        if path in ('/personas.json', '/limbus/personas.json'):
            d = _read_json(PERSONA_F, None)
            if d is None:
                return self._json(404, {'error': 'no personas'})
            return self._json(200, d)
        if path in ('/identities.json', '/limbus/identities.json'):
            body = identities_payload()
            if body is None:
                return self._json(404, {'error': 'no identities'})
            return self._send(200, body)
        return self._json(404, {'error': 'not found'})

    def do_POST(self):
        path = urlparse(self.path).path
        if path in ('/identities/refresh', '/limbus/identities/refresh'):
            if not TOKEN or self.headers.get('X-Limbus-Token') != TOKEN:
                return self._json(403, {'error': 'bad token (LIMBUS_TOKEN not set?)'})
            try:
                with _lock:
                    payload = fetch_identities()
                return self._json(200, {'ok': True, 'count': payload['count'], 'updated': payload['updated']})
            except Exception as e:
                return self._json(500, {'error': str(e)})
        if path in ('/battle', '/limbus/battle'):
            if self.headers.get('X-Limbus-Token') != TOKEN:
                return self._json(403, {'error': 'bad token'})
            try:
                n = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > 8 * 1024 * 1024:
                return self._json(413, {'error': 'bad size'})
            try:
                obj = json.loads(self.rfile.read(n).decode('utf-8'))
            except Exception:
                return self._json(400, {'error': 'bad json'})
            items = obj.get('battles') if isinstance(obj, dict) else obj
            if not isinstance(items, list):
                return self._json(400, {'error': 'missing battles'})
            clean = [b for b in items if isinstance(b, dict) and b.get('t')]
            try:
                saved = save_battles(clean, obj.get('mode') if isinstance(obj, dict) else 'merge')
            except Exception as e:
                return self._json(500, {'error': 'write failed: ' + str(e)})
            return self._json(200, {'ok': True, 'count': saved['count'], 'updated': saved['updated']})
        if path in ('/cmd', '/limbus/cmd', '/state', '/limbus/state', '/personas', '/limbus/personas'):
            if self.headers.get('X-Limbus-Token') != TOKEN:
                return self._json(403, {'error': 'bad token'})
            try:
                n = int(self.headers.get('Content-Length') or 0)
            except ValueError:
                n = 0
            limit = 65536 if path.endswith('/cmd') else (262144 if 'state' in path else 4 * 1024 * 1024)
            if n <= 0 or n > limit:
                return self._json(413, {'error': 'bad size'})
            try:
                obj = json.loads(self.rfile.read(n).decode('utf-8'))
            except Exception:
                return self._json(400, {'error': 'bad json'})
            if not isinstance(obj, dict):
                return self._json(400, {'error': 'bad payload'})
            try:
                if path.endswith('/cmd'):
                    if not obj.get('type'):
                        return self._json(400, {'error': 'missing type'})
                    return self._json(200, {'ok': True, 'id': cmd_push(obj)})
                if 'state' in path:
                    _write_json(STATE_F, obj)
                    return self._json(200, {'ok': True})
                _write_json(PERSONA_F, obj)
                return self._json(200, {'ok': True, 'count': len(obj.get('list') or [])})
            except Exception as e:
                return self._json(500, {'error': str(e)})
        if path not in ('/elo', '/limbus/elo', '/limbus/elo.json'):
            return self._json(404, {'error': 'not found'})
        if self.headers.get('X-Limbus-Token') != TOKEN:
            return self._json(403, {'error': 'bad token'})
        try:
            n = int(self.headers.get('Content-Length') or 0)
        except ValueError:
            n = 0
        if n <= 0 or n > MAX_BODY:
            return self._json(413, {'error': 'bad size'})
        raw = self.rfile.read(n)
        try:
            obj = json.loads(raw.decode('utf-8'))
        except Exception:
            return self._json(400, {'error': 'bad json'})
        if not isinstance(obj, dict) or not isinstance(obj.get('elo'), dict):
            return self._json(400, {'error': 'missing elo'})
        elo = {}
        for k, v in obj['elo'].items():
            if isinstance(k, str) and k.isdigit() and isinstance(v, (int, float)) and not isinstance(v, bool):
                elo[k] = int(max(0, min(4000, v)))
        if not elo:
            return self._json(400, {'error': 'empty elo'})
        payload = {
            'updated': obj.get('updated') or (datetime.datetime.utcnow().isoformat() + 'Z'),
            'version': 1,
            'source': obj.get('source') or 'client sync',
            'elo': elo,
        }
        if isinstance(obj.get('tier'), dict):
            payload['tier'] = obj['tier']
        tmp = DATA + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        try:
            if os.path.exists(DATA):
                try:
                    with open(DATA, 'rb') as src, open(DATA + '.bak', 'wb') as dst:
                        dst.write(src.read())
                except OSError:
                    pass
            os.replace(tmp, DATA)
        except Exception as e:
            try:
                os.remove(tmp)
            except OSError:
                pass
            return self._json(500, {'error': 'write failed: ' + str(e)})
        return self._json(200, {'ok': True, 'count': len(elo), 'updated': payload['updated']})

    def log_message(self, fmt, *args):
        sys.stderr.write('%s - %s\n' % (self.address_string(), fmt % args))

if __name__ == '__main__':
    ThreadingHTTPServer(('127.0.0.1', 7791), Handler).serve_forever()
