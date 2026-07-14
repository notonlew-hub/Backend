import os
from flask import Flask, request, Response, jsonify, stream_with_context
from flask_cors import CORS
from curl_cffi import requests as cffi_requests
import requests as std_requests
import re
import base64
import urllib3
import json
import html
from urllib.parse import urljoin, urlparse, parse_qs, unquote, quote

# Matikan peringatan SSL karena kita akan menembus port aneh & server Rusia
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

app = Flask(__name__, static_url_path='', static_folder='.')
CORS(app, resources={r"/*": {"origins": "*"}})

# ==========================================
# IDENTITAS GLOBAL & PEMBERSIH SUPER
# ==========================================
# Disamakan dengan header di Curl agar tidak dicurigai
GLOBAL_UA = 'Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/137.0.0.0 Mobile Safari/537.36'

def create_op_session():
    session = cffi_requests.Session(impersonate="chrome120", verify=False)
    session.headers.update({"User-Agent": GLOBAL_UA})
    return session

def bersihkan_link(url):
    if not url: return url
    for penanda_bocor in ['quot;', 'vast_url', 'image_url', 'footer_script', 'ads_enabled', 'slug', '"', '}']:
        if penanda_bocor in url: url = url.split(penanda_bocor)[0]
            
    url = re.sub(r'\\u([0-9a-fA-F]{4})', lambda m: chr(int(m.group(1), 16)), url)
    url = re.sub(r'\\x([0-9a-fA-F]{2})', lambda m: chr(int(m.group(1), 16)), url)
    url = url.replace('&amp;', '&').replace('%3D', '=').replace('%3d', '=').replace('%26', '&')
    url = url.replace('\\/', '/').replace('\\', '').replace("'", "")
    # Format spasi jadi %20
    return url.strip(' &?.,;%').replace(' ', '%20') 

def transmutasi_halahgan(url):
    if not url: return url
    if 'dondon.my.id' in url.lower() or 'stor.halahgan.com' in url.lower():
        parsed = urlparse(url)
        path = unquote(parsed.path)
        path = quote(path, safe='/%')
        
        if 'dondon.my.id' in url.lower() and not path.startswith('/stream/'):
            path = '/stream' + path if path.startswith('/') else '/stream/' + path
            
        query = f"?{parsed.query}" if parsed.query else ""
        return f"https://stor.halahgan.com{path}{query}"
    return url

def unpack_js(html_text):
    unpacked_texts = []
    current_html = html_text
    pattern_dean = r"\}\s*\(\s*(['\"])(.*?)\1\s*,\s*(\d+)\s*,\s*(\d+)\s*,\s*(['\"])(.*?)\5\.split\(['\"]\|['\"]\)"
    for _ in range(3):
        found_any = False
        for match in re.finditer(pattern_dean, current_html, re.DOTALL):
            try:
                p, a, c, k = match.group(2), int(match.group(3)), int(match.group(4)), match.group(6).split('|')
                def e(c_val):
                    res = ''
                    if c_val >= a: res += e(c_val // a)
                    rem = c_val % a
                    return res + (chr(rem + 29) if rem > 35 else (str(rem) if rem < 10 else chr(rem + 87)))
                dict_map = {e(i): (k[i] if i < len(k) and k[i] else e(i)) for i in range(c)}
                unpacked_str = re.sub(r'\b\w+\b', lambda m: dict_map.get(m.group(0), m.group(0)), p)
                unpacked_texts.append(unpacked_str.replace('\\\'', "'").replace('\\"', '"').replace('\\\\', '\\'))
                current_html += "\n" + unpacked_texts[-1]
                found_any = True
            except: pass
        if not found_any: break
    for m in re.finditer(r'String\.fromCharCode\s*\(([\d\s,]+)\)', html_text):
        try: unpacked_texts.append(''.join([chr(int(c.strip())) for c in m.group(1).split(',')]))
        except: pass
    return current_html + "\n" + "\n".join(unpacked_texts) if unpacked_texts else html_text

def resolve_short_url(url, session):
    try:
        r = session.get(url, allow_redirects=True, timeout=15)
        new_url = r.url
        match = re.search(r'url=["\']?(https?://[^"\'>]+)', r.text, re.I)
        if match: new_url = match.group(1)
        return new_url
    except Exception: return url

# ==========================================
# GUDANG SCRAPER VIP
# ==========================================
def tembus_wibufile(url, session):
    print(f"\n  [⚡ ACTION] Membedah Wibufile Embed: {url}")
    session.headers.update({'Referer': 'https://samehadaku.email/'})
    try:
        r = session.get(url, timeout=15)
        html_text = unpack_js(r.text).replace('\\/', '/')
        for m in re.finditer(r'atob\s*\(\s*["\']([^"\']+)["\']\s*\)', html_text):
            try: html_text += " " + base64.b64decode(m.group(1)).decode('utf-8').replace('\\/', '/')
            except: pass

        pola_brutal = [
            r'(https?://s\d+\.wibufile\.com/[^"\'<>]+)',
            r'(https?://[^"\'<>]+?\.(?:mp4|m3u8|mkv)[^"\'<>]*)',
            r'file\s*:\s*["\']([^"\']+)["\']',
            r'src\s*:\s*["\']([^"\']+)["\']',
            r'<source[^>]+src=["\']([^"\']+)["\']'
        ]
        
        for pola in pola_brutal:
            for match in re.findall(pola, html_text, re.I):
                l_cl = bersihkan_link(match)
                if l_cl.startswith('/'): l_cl = urljoin(url, l_cl)
                if any(ext in l_cl.lower() for ext in ['.mp4', '.m3u8', '.mkv']) and ('wibufile' in l_cl.lower() or 'video' in l_cl.lower()):
                    print(f"  [✅ BERHASIL] Link Wibufile Ditemukan: {l_cl}")
                    return l_cl
    except Exception as e:
        print(f"  [💥 WIBUFILE GAGAL] {e}")
    return None

def tembus_krakenfiles(url, session):
    session.headers.update({'Referer': 'https://krakenfiles.com/'})
    try:
        r = session.get(url, timeout=15)
        match_source = re.search(r'<source[^>]+src=["\']([^"\']+)["\']', r.text, re.I)
        if match_source:
            vid_url = match_source.group(1)
            if vid_url.startswith('//'): vid_url = 'https:' + vid_url
            return bersihkan_link(vid_url)
        match_file = re.search(r'file\s*:\s*["\']([^"\']+)["\']', r.text, re.I)
        if match_file:
            vid_url = match_file.group(1)
            if vid_url.startswith('//'): vid_url = 'https:' + vid_url
            return bersihkan_link(vid_url)
        match_ext = re.search(r'(https?://[^"\'<>]+?\.(?:mp4|m3u8)[^"\'<>]*)', r.text, re.I)
        if match_ext: return bersihkan_link(match_ext.group(1))
    except Exception: pass
    return None

def tembus_dailymotion(url, session):
    try:
        video_id = None
        qs = parse_qs(urlparse(url).query)
        if 'video' in qs: video_id = qs['video'][0]
        if not video_id:
            match = re.search(r'(?:video/|dai\.ly/)([a-zA-Z0-9]+)', url)
            if match: video_id = match.group(1)
        if video_id:
            api_url = f"https://www.dailymotion.com/player/metadata/video/{video_id}"
            r = session.get(api_url, timeout=10)
            meta = r.json()
            qualities = meta.get('qualities', {})
            if 'auto' in qualities and qualities['auto']: return bersihkan_link(qualities['auto'][0]['url'])
            for res in ['1080', '720', '480', '380', '240', '144']:
                if res in qualities and qualities[res]: return bersihkan_link(qualities[res][0]['url'])
    except Exception: pass
    return None

def tembus_okru(url, session):
    try:
        r = session.get(url, timeout=15)
        html_text = html.unescape(r.text).replace('\\/', '/')
        match_m3u8 = re.search(r'(https?://[^"\'<>]+?\.m3u8[^"\'<>]*)', html_text, re.I)
        if match_m3u8: return bersihkan_link(unquote(match_m3u8.group(1)))
        metadata_url = None
        match = re.search(r'data-options=(["\'])(.*?)\1', r.text)
        if match:
            try:
                options_str = html.unescape(match.group(2))
                data = json.loads(options_str)
                flashvars = data.get('flashvars', {})
                if 'metadata' in flashvars:
                    try:
                        meta_direct = json.loads(flashvars['metadata'])
                        videos = meta_direct.get('videos', [])
                        if videos: return bersihkan_link(unquote(videos[-1]['url']))
                    except: pass
                metadata_url = flashvars.get('metadataUrl')
            except: pass
        if not metadata_url:
            meta_match = re.search(r'metadataUrl["\']?\s*:\s*["\']([^"\']+)', html_text)
            if meta_match: metadata_url = meta_match.group(1)
        if metadata_url:
            metadata_url = unquote(metadata_url).replace('&amp;', '&')
            if not metadata_url.startswith('http'):
                metadata_url = 'https://ok.ru' + (metadata_url if metadata_url.startswith('/') else '/' + metadata_url)
            r_meta = session.post(metadata_url, headers={'Referer': url, 'Accept': 'application/json'}, timeout=10)
            meta_json = r_meta.json()
            if meta_json.get('hlsManifestUrl'): return bersihkan_link(unquote(meta_json['hlsManifestUrl']))
            videos = meta_json.get('videos', [])
            if videos: return bersihkan_link(unquote(videos[-1]['url']))
    except Exception: pass
    return None

def tembus_yourupload(url, session):
    session.headers.update({'Referer': url})
    try:
        r = session.get(url, timeout=15)
        match_meta = re.search(r'property="og:video"\s+content="([^"]+)"', r.text, re.I)
        if match_meta: return bersihkan_link(match_meta.group(1))
        match_jw = re.search(r'file\s*:\s*[\'"](https?://[^\'"]+vidcache[^\'"]+)[\'"]', r.text, re.I)
        if match_jw: return bersihkan_link(match_jw.group(1))
        match_dl = re.search(r'href=["\'](https?://[^"\']+download[^"\']+)["\']', r.text, re.I)
        if match_dl: return bersihkan_link(match_dl.group(1))
    except Exception: pass
    return None

def tembus_vidhide(url, session):
    if '/v/' in url: url = url.replace('/v/', '/embed/')
    session.headers.update({'Referer': url})
    try:
        r = session.get(url, timeout=15)
        html_unpacked = unpack_js(r.text).replace('\\/', '/')
        for m in re.finditer(r'atob\s*\(\s*["\']([^"\']+)["\']\s*\)', html_unpacked):
            try: html_unpacked += " " + base64.b64decode(m.group(1)).decode('utf-8').replace('\\/', '/')
            except: pass
        match_m3u8 = re.search(r'(https?://[^"\'<>]+?\.m3u8[^"\'<>]*)', html_unpacked, re.I)
        if match_m3u8: return bersihkan_link(match_m3u8.group(1))
        match_mp4 = re.search(r'(https?://[^"\'<>]+?\.mp4[^"\'<>]*)', html_unpacked, re.I)
        if match_mp4: return bersihkan_link(match_mp4.group(1))
    except Exception: pass
    return None

def tembus_blogger(url, session):
    semua_link = []
    try:
        token = parse_qs(urlparse(url).query).get('token', [None])[0]
        if token:
            payload = {"f.req": f'[[["WcwnYd","[\\"{token}\\",null,0]",null,"generic"]]]'}
            r = session.post("https://www.blogger.com/_/BloggerVideoPlayerUi/data/batchexecute?rpcids=WcwnYd&source-path=%2Fvideo.g&hl=id&rt=c", 
                             headers={'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8', 'Referer': url, 'Origin': 'https://www.blogger.com'}, data=payload, timeout=15)
            for link in re.findall(r'(https?://[a-zA-Z0-9_.-]+googlevideo\.com/videoplayback[^"\'<>]+)', r.text.replace('\\/', '/')):
                semua_link.append(bersihkan_link(link))
            if semua_link: return semua_link[-1]
    except Exception: pass
    return None

def tembus_filedon(url, session, valid_referer):
    session.headers.update({'Referer': valid_referer})
    try:
        r = session.get(url, timeout=15)
        combined_data = unpack_js(r.text).replace('\\/', '/')
        api_url = urljoin(url, 'json?key=embed_video_link')
        try:
            r_api = session.get(api_url, headers={'Referer': url}, timeout=10)
            if r_api.status_code == 200: combined_data += "\n" + r_api.text.replace('\\/', '/')
        except: pass
        for m in re.finditer(r'(?:["\'])([A-Za-z0-9+/]{40,}=*)(?:["\'])', combined_data):
            try: combined_data += "\n" + base64.b64decode(m.group(1)).decode('utf-8').replace('\\/', '/')
            except: pass
        match_r2 = re.search(r'(https?://[a-zA-Z0-9.-]+\.cloudflarestorage\.com/[^"\'<>]+)', combined_data)
        if match_r2: return bersihkan_link(match_r2.group(1))
        match_mp4 = re.search(r'(https?://[^"\'<>]+?\.mp4[^"\'<>]*)', combined_data, re.I)
        if match_mp4: return bersihkan_link(match_mp4.group(1))
    except Exception: pass
    return None

def tembus_mitedrive(url, session, valid_referer):
    print(f"\n  [⚡ ACTION] Membedah Mitedrive/Berkasdrive: {url}")
    session.headers.update({'Referer': valid_referer, 'Accept': '*/*'})
    cek_url = url
    try:
        qs = parse_qs(urlparse(url).query)
        if 'id' in qs and len(qs['id'][0]) > 15:
            try:
                b64_str = qs['id'][0]
                pad = len(b64_str) % 4
                if pad: b64_str += '=' * (4 - pad)
                decoded = base64.b64decode(b64_str).decode('utf-8')
                if decoded.startswith('http'): 
                    cek_url = decoded
                    print(f"  [🔍 DECODE] Target asli ditemukan: {cek_url}")
            except: pass

        r = session.get(cek_url, timeout=15)
        html_text = unpack_js(r.text)
        
        for m in re.finditer(r'atob\s*\(\s*["\']([^"\']+)["\']\s*\)', html_text):
            try: html_text += " " + base64.b64decode(m.group(1)).decode('utf-8').replace('\\/', '/')
            except: pass
            
        vid_path = urlparse(r.url).path
        if '/view/' in vid_path:
            embed_url = r.url.replace('/view/', '/embed/')
            try:
                r_embed = session.get(embed_url, headers={'Referer': r.url}, timeout=10)
                html_text += " " + unpack_js(r_embed.text)
            except: pass
            
        try:
            vid_id = vid_path.strip('/').split('/')[-1]
            dom_api = f"{urlparse(r.url).scheme}://{urlparse(r.url).netloc}"
            print(f"  [🔍 API PROBE] Menembak API Source: {dom_api}/api/source/{vid_id}")
            
            for ep in [f"{dom_api}/api/source/{vid_id}", f"{dom_api}/source/{vid_id}"]:
                try:
                    payload = {'r': valid_referer, 'd': dom_api.replace('https://', '')}
                    r_post = session.post(ep, headers={'X-Requested-With':'XMLHttpRequest', 'Referer': r.url}, data=payload, timeout=5)
                    print(f"  [🔍 HASIL API] -> {r_post.text[:100]}...")
                    
                    try:
                        json_data = r_post.json()
                        if 'data' in json_data:
                            if isinstance(json_data['data'], list):
                                for item in json_data['data']:
                                    if isinstance(item, dict) and 'file' in item: html_text += f' "{item["file"]}" '
                            elif isinstance(json_data['data'], str):
                                html_text += f' "{json_data["data"]}" '
                        
                        for val in json_data.values():
                            if isinstance(val, str) and ('http' in val or '//' in val): html_text += f' "{val}" '
                    except: html_text += " " + r_post.text
                except: pass
        except: pass

        pola_brutal = [
            r'(https?://stor\.halahgan\.com[^"\'<>]+)',
            r'(https?://[a-zA-Z0-9.-]+dondon\.my\.id/[^"\'<>]+)',
            r'(https?://[a-zA-Z0-9.-]+\.cloudflarestorage\.com/[^"\'<>]+)',
            r'(https?://[a-zA-Z0-9_.-]+googlevideo\.com/videoplayback[^"\'<>]+)',
            r'<source[^>]+src=["\']([^"\']+(?:\.mp4|\.m3u8|\.mkv)[^"\']*)["\']',
            r'(?:file|source|url|link)\s*:\s*["\']([^"\']+(?:\.mp4|\.m3u8|\.mkv)[^"\']*)["\']',
        ]
        
        for pola in pola_brutal:
            for l in re.findall(pola, html_text, re.I):
                l_cl = bersihkan_link(l)
                if l_cl.startswith('/'): l_cl = urljoin(r.url, l_cl)
                if any(bad in l_cl.lower() for bad in ['.png', '.jpg', '.css', '.js']): continue
                if any(ext in l_cl.lower() for ext in ['.mp4', '.m3u8', '.mkv', 'googlevideo', 'cloudflarestorage', 'dondon.my.id', 'stor.halahgan.com']):
                    print(f"  [✅ BERHASIL] Link Mitedrive Ditemukan: {l_cl}")
                    return transmutasi_halahgan(l_cl) 
    except Exception as e: 
        print(f"  [💥 MITEDRIVE GAGAL] {e}")
        
    return None

def tembus_halahgan(url, session):
    print(f"\n  [⚡ ACTION] Membedah Halahgan (Mode Detektif): {url}")
    
    try:
        parsed = urlparse(url)
        path_parts = [p for p in parsed.path.split('/') if p]
        vid_id = path_parts[-1] if path_parts else ''
        
        session.headers.update({
            'Authority': parsed.netloc,
            'Accept': '*/*',
            'Referer': url
        })
        
        if vid_id:
            api_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}?action=stream-url&id={vid_id}"
            print(f"  [🔍 API PROBE] Menembak API JSON (GET): {api_url}")
            
            r_api = session.get(api_url, timeout=10)
            if r_api.status_code == 200:
                try:
                    data = r_api.json()
                    if data.get('ok') and data.get('url'):
                        print(f"  [✅ BERHASIL] Ditemukan dari API JSON: {data['url']}")
                        return bersihkan_link(data['url'])
                except Exception as e:
                    print(f"  [⚠️ WARNING] Gagal parse JSON API: {e}")

        print("  [🔄 FALLBACK] Mencari lewat Regex Forensik HTML...")
        r = session.get(url, timeout=15, allow_redirects=True)
        print(f"  [🔍 DEBUG] Status Code Halaman: {r.status_code}")
        
        if 'video' in r.headers.get('Content-Type', '').lower() or 'octet-stream' in r.headers.get('Content-Type', '').lower():
            return bersihkan_link(r.url)
            
        html_text = r.text
        html_unpacked = unpack_js(html_text).replace('\\/', '/')
        gabungan = html_text + " " + html_unpacked + " " + unquote(html_unpacked)

        pola_brutal = [
            r'(https?://stor\.halahgan\.com[^"\'<>]+)',
            r'(/stream/[^"\'<>]+?\.mp4)'
        ]
        
        for pola in pola_brutal:
            for match in re.finditer(pola, gabungan, re.I):
                hasil = match.group(1)
                if hasil.startswith('/'): hasil = "https://stor.halahgan.com" + hasil
                if '.mp4' in hasil.lower() or '.m3u8' in hasil.lower():
                    print(f"  [✅ BERHASIL] Ditemukan dari jejak forensik: {hasil}")
                    return bersihkan_link(hasil)
                    
    except Exception as e:
        print(f"  [💥 HALAHGAN GAGAL] {e}")
        
    return None

def cari_link_video(html_text, target_url):
    html_text = unpack_js(html_text).replace('\\/', '/')
    for m in re.finditer(r'atob\s*\(\s*["\']([^"\']+)["\']\s*\)', html_text):
        try: html_text += " " + base64.b64decode(m.group(1)).decode('utf-8').replace('\\/', '/')
        except: pass
        
    raw_links = []
    raw_links.extend(re.findall(r'(https?://[a-zA-Z0-9.-]+\.cloudflarestorage\.com/[^"\'<>]+)', html_text))
    raw_links.extend(re.findall(r'(https?://[a-zA-Z0-9_.-]+googlevideo\.com/videoplayback[^"\'<>]+)', html_text))
    raw_links.extend(re.findall(r'play_url["\\]*?:["\\]*?(https?://[^"\'<>]+)', html_text))
    raw_links.extend(re.findall(r'(https?://[^"\'<>]+?\.(?:mp4|m3u8)[^"\'<>]*)', html_text, re.I))
    
    bad_exts = ['.webmanifest', '.png', '.jpg', '.jpeg', '.gif', '.svg', '.ico', '.css', '.js', '.json', '.txt', '.vtt', '.srt', '.woff', '.ttf']
    semua_link_ditemukan = []
    
    for l in raw_links:
        l_clean = bersihkan_link(l)
        if len(l_clean) < 20 or l_clean.count('/') < 3 or l_clean == bersihkan_link(target_url): continue
        if '/dl/' in l_clean.lower() and 'halahgan.com' in l_clean.lower(): continue
        if any(ext in l_clean.lower() for ext in bad_exts): continue
        if '.php' in l_clean.lower() or '?id=' in l_clean.lower() or 'ads' in l_clean.lower() or 'facebook' in l_clean.lower(): continue
        
        is_video = False
        if '.mp4' in l_clean.lower() or '.m3u8' in l_clean.lower(): is_video = True
        elif 'googlevideo.com' in l_clean.lower() or 'cloudflarestorage' in l_clean.lower(): is_video = True
        elif 'stordl' in l_clean.lower() or 'mp4upload' in l_clean.lower() or 'wibufile.com' in l_clean.lower() or 'filedon' in l_clean.lower() or 'krakenfiles.com' in l_clean.lower(): is_video = True
        
        if is_video and l_clean not in semua_link_ditemukan:
            semua_link_ditemukan.append(l_clean)

    if not semua_link_ditemukan: return None, []
    
    best_link = semua_link_ditemukan[0]
    for l in semua_link_ditemukan:
        if any(vip in l for vip in ['cloudflarestorage', 'cdn.stor.co.id', 'googlevideo.com', 'stor.co.id', 'stor.halahgan.com/stream', 'stordl', 'mp4upload', 'wibufile', 'krakenfiles.com']):
            best_link = l; break
    return best_link, semua_link_ditemukan

# ==========================================
# ENDPOINT SCRAPE
# ==========================================
@app.route('/api/scrape', methods=['GET'])
def api_scrape():
    target_url = request.args.get('url')
    karcis_cookie = request.args.get('cookie', '')

    print(f"\n=======================================================")
    print(f"📡 [MENGANALISIS TARGET Awal] : {target_url}")
    
    if not target_url: return jsonify({"status": "error", "message": "URL kosong"}), 400
    
    decode_url = target_url
    try:
        qs = parse_qs(urlparse(target_url).query)
        if 'url' in qs and ('http' in qs['url'][0] or 'https' in qs['url'][0]):
            decode_url = qs['url'][0].replace('https:/', 'https://') if qs['url'][0].startswith('https:/') and not qs['url'][0].startswith('https://') else qs['url'][0]
        elif 'id' in qs and len(qs['id'][0]) > 20 and ' ' not in qs['id'][0]:
            decoded = base64.b64decode(qs['id'][0]).decode('utf-8')
            if decoded.startswith('http'): decode_url = decoded
    except: pass
    
    if any(blacklisted in decode_url.lower() for blacklisted in ['mega.nz', 'abyssplayer.com', 'awstream', 'idocdn']):
        return jsonify({"status": "error", "message": "JAUH-JAUH SANA! Server Blacklist!", "all_links": []}), 400
    
    referer_header = request.headers.get('Referer', '')
    if 'samehadaku' in referer_header.lower() or 'samehadaku' in decode_url.lower() or 'wibufile' in decode_url.lower(): referer_sakti = 'https://samehadaku.email/'
    elif 'mitedrive' in decode_url.lower() or 'berkasdrive' in decode_url.lower(): referer_sakti = 'https://dl.berkasdrive.com/'
    else: referer_sakti = 'https://nimegami.id/'
        
    session = create_op_session()
    session.headers.update({'Referer': referer_sakti})
    
    if karcis_cookie: 
        session.headers.update({'Cookie': karcis_cookie})
    
    if 'short.icu' in decode_url.lower() or 'bit.ly' in decode_url.lower(): decode_url = resolve_short_url(decode_url, session)
    
    target_lower = decode_url.lower()
    is_embed_or_wrapper = any(x in target_lower for x in ['embed', 'api.', ':9004', '.php', '?id=', '/streaming/', '/view/', 'blogger.com/video.g'])
    is_direct_cdn = bool(re.search(r's\d+\.wibufile\.com', target_lower))
    
    if ('.mp4' in target_lower or '.m3u8' in target_lower or is_direct_cdn) and not is_embed_or_wrapper:
        final_url = transmutasi_halahgan(bersihkan_link(decode_url))
        return jsonify({"status": "success", "url": final_url, "referer": referer_sakti, "all_links": [final_url]})
    
    mp4_url = None
    all_links_found = []
    
    try:
        if 'wibufile' in target_lower:
            mp4_url = tembus_wibufile(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        if not mp4_url and 'yourupload.com' in target_lower:
            mp4_url = tembus_yourupload(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        if not mp4_url and any(x in target_lower for x in ['vidhide', 'callistanise']):
            mp4_url = tembus_vidhide(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        if not mp4_url and 'filedon' in target_lower:
            mp4_url = tembus_filedon(decode_url, session, referer_sakti)
            if mp4_url: all_links_found.append(mp4_url)
        if not mp4_url and 'blogger.com/video.g' in target_lower:
            mp4_url = tembus_blogger(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        if not mp4_url and any(x in target_lower for x in ['mitedrive', 'berkasdrive']):
            mp4_url = tembus_mitedrive(decode_url, session, referer_sakti)
            if mp4_url: all_links_found.append(mp4_url)
        if not mp4_url and 'ok.ru' in target_lower:
            mp4_url = tembus_okru(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        if not mp4_url and any(x in target_lower for x in ['dailymotion.com', 'dai.ly']):
            mp4_url = tembus_dailymotion(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        if not mp4_url and 'krakenfiles.com' in target_lower:
            mp4_url = tembus_krakenfiles(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        if not mp4_url and 'stordl.halahgan.com' in target_lower:
            mp4_url = tembus_halahgan(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)

        if not mp4_url:
            r = session.get(decode_url, allow_redirects=True, timeout=15)
            if 'video' in r.headers.get('Content-Type', '').lower() or 'octet-stream' in r.headers.get('Content-Type', '').lower():
                mp4_url = r.url
                all_links_found.append(r.url)
            else:
                mp4_url, bedah_links = cari_link_video(r.text, r.url)
                all_links_found.extend(bedah_links)

        if mp4_url: 
            final_mp4 = bersihkan_link(transmutasi_halahgan(mp4_url))
            
            if 'halahgan.com' in final_mp4.lower():
                print("\n  [🔍 SMART VERIFY] Mengecek inkonsistensi nama file Halahgan...")
                try:
                    probe_headers = {'User-Agent': GLOBAL_UA, 'Referer': referer_sakti, 'Range': 'bytes=0-10'}
                    probe = session.get(final_mp4, headers=probe_headers, timeout=7)
                    if probe.status_code == 404:
                        print("  [🔄 SMART VERIFY] 404 Ditemukan! Menghapus kurung pada nama file...")
                        parsed_url = urlparse(final_mp4)
                        path_parts = parsed_url.path.split('/')
                        if path_parts:
                            filename = path_parts[-1]
                            clean_filename = re.sub(r'(%5B|%5D|%28|%29|\[|\]|\(|\))', '', filename, flags=re.IGNORECASE)
                            path_parts[-1] = clean_filename
                            new_path = '/'.join(path_parts)
                            stripped_mp4 = f"{parsed_url.scheme}://{parsed_url.netloc}{new_path}{'?' + parsed_url.query if parsed_url.query else ''}"
                            
                            print(f"  [🔍 SMART VERIFY] Mencoba versi bersih: {stripped_mp4}")
                            probe2 = session.get(stripped_mp4, headers=probe_headers, timeout=7)
                            if probe2.status_code < 400:
                                print("  [✅ SMART VERIFY] Versi bersih berhasil!")
                                final_mp4 = stripped_mp4
                    else:
                        print(f"  [✅ SMART VERIFY] Versi original ({probe.status_code}) VALID!")
                except Exception as e:
                    print(f"  [⚠️ SMART VERIFY GAGAL] {e}")

            print(f"\n  [✅ FINAL MATCH] URL Video: {final_mp4}")
            return jsonify({"status": "success", "url": final_mp4, "referer": referer_sakti, "all_links": list(set(all_links_found))})
        
        print(f"  [❌ GAGAL MATCH] Tidak menemukan url video.")
        return jsonify({"status": "error", "message": "ZONK - Gagal membedah website", "all_links": []}), 404
    except Exception as e: 
        print(f"  [🚨 EXCEPTION CRASH] {str(e)}")
        return jsonify({"status": "error", "message": str(e), "all_links": []}), 500

# ==========================================
# ENDPOINT PROXY STREAMING
# ==========================================
@app.route('/api/stream')
@app.route('/api/proxy')
def api_proxy():
    video_url = request.args.get('url', '')
    ref_asli = request.args.get('referer', '')
    karcis_cookie = request.args.get('cookie', '')
    
    if not video_url: return "URL kosong", 400
    
    if any(bad in video_url.lower() for bad in ['mega.nz', 'abyssplayer.com', 'awstream', 'idocdn']): 
        return "Server Blacklist Terdeteksi!", 403

    if 'X-Amz' not in video_url and 'expire=' not in video_url:
        for key, value in request.args.items():
            if key not in ['url', 'referer', 'cookie'] and f"{key}=" not in video_url: video_url += f"&{key}={value}"
            
    video_url = bersihkan_link(video_url)
    video_url = transmutasi_halahgan(video_url)
    if 'stor.halahgan.com/dl/' in video_url: video_url = video_url.replace('/dl/', '/stream/')
    
    perlu_dicegat = any(x in video_url.lower() for x in ['.php', '/streaming/', '?id=', '/view/', 'dlgan.space', 'wibufile.com/embed', 'api.wibufile.com', 'blogger.com/video.g', 'filedon', 'mitedrive', 'berkasdrive', 'yourupload.com/embed', 'vidhidepro.com/v/', 'callistanise.com/v/', 'ok.ru/videoembed', 'dailymotion.com/player', 'krakenfiles.com/embed-video'])
    if 'googlevideo.com' in video_url.lower() or 'cloudflarestorage' in video_url.lower() or 'googleusercontent.com' in video_url.lower(): perlu_dicegat = False

    if perlu_dicegat:
        session = create_op_session()
        if karcis_cookie: session.headers.update({'Cookie': karcis_cookie})
        
        real_mp4 = None
        cek_url = video_url
        try:
            qs = parse_qs(urlparse(video_url).query)
            if 'url' in qs and ('http' in qs['url'][0] or 'https' in qs['url'][0]):
                cek_url = qs['url'][0].replace('https:/', 'https://') if qs['url'][0].startswith('https:/') and not qs['url'][0].startswith('https://') else qs['url'][0]
        except: pass

        if 'wibufile' in cek_url.lower(): real_mp4 = tembus_wibufile(cek_url, session)
        elif 'filedon' in cek_url.lower(): real_mp4 = tembus_filedon(cek_url, session, ref_asli if ref_asli else 'https://nimegami.id/')
        elif 'yourupload.com' in cek_url.lower(): real_mp4 = tembus_yourupload(cek_url, session)
        elif any(x in cek_url.lower() for x in ['vidhide', 'callistanise']): real_mp4 = tembus_vidhide(cek_url, session)
        elif 'blogger.com/video.g' in cek_url.lower(): real_mp4 = tembus_blogger(cek_url, session)
        elif any(x in cek_url.lower() for x in ['mitedrive', 'berkasdrive']): real_mp4 = tembus_mitedrive(cek_url, session, ref_asli if ref_asli else 'https://dl.berkasdrive.com/')
        elif 'ok.ru' in cek_url.lower(): real_mp4 = tembus_okru(cek_url, session)
        elif any(x in cek_url.lower() for x in ['dailymotion.com', 'dai.ly']): real_mp4 = tembus_dailymotion(cek_url, session)
        elif 'krakenfiles.com' in cek_url.lower(): real_mp4 = tembus_krakenfiles(cek_url, session)
        elif 'stordl.halahgan.com' in cek_url.lower(): real_mp4 = tembus_halahgan(cek_url, session)

        if not real_mp4:
            try:
                r_probe = session.get(cek_url, timeout=15)
                if 'video' in r_probe.headers.get('Content-Type', '').lower() or 'octet-stream' in r_probe.headers.get('Content-Type', '').lower(): real_mp4 = r_probe.url
                else: real_mp4, _ = cari_link_video(r_probe.text, r_probe.url)
            except: pass

        if real_mp4:
            video_url = bersihkan_link(real_mp4)
            video_url = transmutasi_halahgan(video_url)
            if 'wibufile' in real_mp4: ref_asli = 'https://wibufile.com/'
            elif 'googlevideo' in real_mp4: ref_asli = 'https://www.blogger.com/'
            elif 'filedon' in cek_url.lower(): ref_asli = cek_url
            elif 'krakenfiles.com' in real_mp4: ref_asli = 'https://krakenfiles.com/'
        else: 
            return "ZONK - Gagal Intercept Webpage", 404

    url_lower = video_url.lower()
    ref_sakti = 'https://nimegami.id/' 
    
    if 'wibufile' in url_lower or re.search(r's\d+\.wibufile', url_lower): ref_sakti = 'https://wibufile.com/'
    elif 'filedon' in url_lower or 'cloudflarestorage' in url_lower: ref_sakti = 'https://filedon.co/'
    elif 'mitedrive' in url_lower or 'berkasdrive' in url_lower: ref_sakti = 'https://dl.berkasdrive.com/'
    elif 'halahgan' in url_lower: ref_sakti = 'https://stordl.halahgan.com/'
    elif 'yourupload' in url_lower or 'vidcache.net:81' in url_lower: ref_sakti = 'https://www.yourupload.com/'
    elif any(x in url_lower for x in ['vidhide', 'vidcache', 'callistanise', 'dramiyos']): ref_sakti = 'https://vidhidepro.com/'
    elif 'googlevideo' in url_lower: ref_sakti = 'https://www.blogger.com/'
    elif 'dailymotion' in url_lower: ref_sakti = 'https://www.dailymotion.com/'
    elif any(x in url_lower for x in ['ok.ru', 'vkuser.net', 'vkvideo', 'odnoklassniki']): ref_sakti = 'https://ok.ru/'
    elif 'krakenfiles.com' in url_lower: ref_sakti = 'https://krakenfiles.com/'
    elif ref_asli: ref_sakti = ref_asli
    
    headers = {
        'User-Agent': GLOBAL_UA,
        'Referer': ref_sakti,
        'Origin': ref_sakti.rstrip('/'), 
        'Accept': '*/*',
        'Connection': 'keep-alive'
    }
    
    if 'halahgan' in url_lower:
        headers.update({
            'Authority': 'stor.halahgan.com',
            'Sec-Fetch-Dest': 'video',
            'Sec-Fetch-Mode': 'no-cors',
            'Sec-Fetch-Site': 'same-site',
        })

    if karcis_cookie: 
        headers['Cookie'] = karcis_cookie
    
    req_range = request.headers.get('Range')
    if req_range and not ('.m3u8' in url_lower or 'mpegurl' in url_lower):
        headers['Range'] = req_range
        
    def perform_request(target_url, use_cffi=False):
        if use_cffi:
            sess = create_op_session()
            if karcis_cookie: sess.headers.update({'Cookie': karcis_cookie})
            resp = sess.get(target_url, headers=headers, stream=True, allow_redirects=True, timeout=15)
        else:
            resp = std_requests.get(target_url, headers=headers, stream=True, allow_redirects=True, verify=False, timeout=7)
        
        if resp.status_code == 404 and 'halahgan.com' in target_url.lower():
            print("  [🔄 SMART RETRY] URL Proxy Halahgan 404, mencoba versi tanpa kurung...")
            parsed_url = urlparse(target_url)
            path_parts = parsed_url.path.split('/')
            if path_parts:
                filename = path_parts[-1]
                clean_filename = re.sub(r'(%5B|%5D|%28|%29|\[|\]|\(|\))', '', filename, flags=re.IGNORECASE)
                path_parts[-1] = clean_filename
                new_path = '/'.join(path_parts)
                stripped = f"{parsed_url.scheme}://{parsed_url.netloc}{new_path}{'?' + parsed_url.query if parsed_url.query else ''}"
                
                if use_cffi:
                    resp2 = sess.get(stripped, headers=headers, stream=True, allow_redirects=True, timeout=15)
                else:
                    resp2 = std_requests.get(stripped, headers=headers, stream=True, allow_redirects=True, verify=False, timeout=7)
                
                if resp2.status_code < 400:
                    return resp2, stripped
        return resp, target_url

    try:
        domain_galak = any(x in url_lower for x in ['wibufile', 'halahgan', 'stordl', 'filedon', 'krakenfiles', 'mitedrive', 'berkasdrive'])
        
        if domain_galak:
            r, video_url = perform_request(video_url, use_cffi=True)
        else:
            try:
                r, video_url = perform_request(video_url, use_cffi=False)
                if r.status_code >= 400:
                    r, video_url = perform_request(video_url, use_cffi=True)
            except Exception:
                r, video_url = perform_request(video_url, use_cffi=True)
            
        if r.status_code >= 400: 
            return f"Gudang memblokir proxy (Code: {r.status_code})", r.status_code

        if '.m3u8' in url_lower or 'mpegurl' in r.headers.get('Content-Type', '').lower():
            text_content = r.content.decode('utf-8', errors='ignore')
            lines = text_content.splitlines()
            rewritten_lines = []
            for line in lines:
                line = line.strip()
                if not line: continue
                if line.startswith('#'):
                    if 'URI="' in line:
                        def replacer(match):
                            uri = match.group(1)
                            if not uri.startswith('http'): uri = urljoin(video_url, uri)
                            return f'URI="/api/proxy?url={quote(uri, safe="")}&referer={quote(ref_sakti, safe="")}&cookie={quote(karcis_cookie, safe="")}"'
                        line = re.sub(r'URI="([^"]+)"', replacer, line)
                    rewritten_lines.append(line)
                else:
                    abs_uri = line if line.startswith('http') else urljoin(video_url, line)
                    rewritten_lines.append(f"/api/proxy?url={quote(abs_uri, safe='')}&referer={quote(ref_sakti, safe='')}&cookie={quote(karcis_cookie, safe='')}")
            return Response("\n".join(rewritten_lines), status=200, headers={'Content-Type': 'application/vnd.apple.mpegurl', 'Access-Control-Allow-Origin': '*'})
            
        def generate():
            try:
                for chunk in r.iter_content(chunk_size=1024 * 1024): 
                    if chunk: yield chunk
            except GeneratorExit: 
                r.close()
                
        resp_headers = {'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'Range', 'Access-Control-Expose-Headers': 'Content-Length, Content-Range, Accept-Ranges', 'Accept-Ranges': 'bytes', 'Cache-Control': 'no-cache'}
        for h in ['Content-Type', 'Content-Length', 'Content-Range']:
            if h in r.headers: resp_headers[h] = r.headers[h]
        if 'Content-Type' not in resp_headers: resp_headers['Content-Type'] = 'video/mp4'
            
        return Response(stream_with_context(generate()), status=r.status_code, headers=resp_headers)
    except Exception as e: 
        return str(e), 500

if __name__ == '__main__':
    print("==================================================================")
    print("🚀 PYTHON HYBRID STREAMER (V77 - MODE DETEKTIF HALAHGAN)          ")
    print("==================================================================")
    port = int(os.environ.get("PORT", 3001))
    app.run(host='0.0.0.0', port=port, debug=False, threaded=True)
