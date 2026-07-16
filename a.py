import os
import time
from flask import Flask, request, Response, jsonify, stream_with_context, redirect
from flask_cors import CORS
from curl_cffi import requests as cffi_requests
import requests as std_requests
import re
import base64
import urllib3
import json
import html
from urllib.parse import urljoin, urlparse, parse_qs, unquote, quote

# Matikan peringatan SSL
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

app = Flask(__name__, static_url_path='', static_folder='.')
CORS(app, resources={r"/*": {"origins": "*"}})

# ==========================================
# IDENTITAS & SMART CACHE SYSTEM
# ==========================================
GLOBAL_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
SCRAPE_CACHE = {}

# GLOBAL SESSION UNTUK KEEP-ALIVE (Bikin Skip Video Instan!)
STD_SESSION = std_requests.Session()

def get_cache(url):
    if url in SCRAPE_CACHE:
        timestamp, data = SCRAPE_CACHE[url]
        if time.time() - timestamp < 7200: # Bertahan 2 Jam di memori
            return data
    return None

def set_cache(url, data):
    SCRAPE_CACHE[url] = (time.time(), data)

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
    return url.strip(' &?.,;%').replace(' ', '%20') 

def transmutasi_halahgan(url):
    if not url: return url
    if 'dondon.my.id' in url.lower() or 'stor.halahgan.com' in url.lower():
        parsed = urlparse(url)
        path = unquote(parsed.path)
        if path.startswith('/dl/'): path = path.replace('/dl/', '/stream/', 1)
        elif 'dondon.my.id' in url.lower() and not path.startswith('/stream/'):
            if not path.startswith('/'): path = '/' + path
            path = '/stream' + path
        path = quote(path, safe='/%')
        query = f"?{parsed.query}" if parsed.query else ""
        return f"https://stor.halahgan.com{path}{query}"
    return url

def decrypt_xor(b64_str, key):
    try:
        raw_bytes = base64.b64decode(b64_str)
        key_bytes = key.encode('utf-8')
        result = bytearray()
        for i in range(len(raw_bytes)): result.append(raw_bytes[i] ^ key_bytes[i % len(key_bytes)])
        return result.decode('utf-8', errors='ignore')
    except Exception: return ""

def unpack_js(html_text):
    unpacked_texts = []
    current_html = html_text
    pattern_xor = r'k\s*=\s*["\']([^"\']+)["\'].*?b\s*=\s*atob\(\s*["\']([^"\']+)["\']\s*\)'
    for m in re.finditer(pattern_xor, current_html, re.I | re.DOTALL):
        key = m.group(1); b64 = m.group(2)
        decrypted = decrypt_xor(b64, key)
        if decrypted: unpacked_texts.append(decrypted); current_html += "\n" + decrypted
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
                    if rem > 35: res += chr(rem + 29)
                    else: res += str(rem) if rem < 10 else chr(rem + 87)
                    return res
                dict_map = {e(i): (k[i] if i < len(k) and k[i] else e(i)) for i in range(c)}
                unpacked_str = re.sub(r'\b\w+\b', lambda m: dict_map.get(m.group(0), m.group(0)), p)
                unpacked_texts.append(unpacked_str)
                current_html += "\n" + unpacked_str
                found_any = True
            except: pass
        if not found_any: break
    return current_html + "\n" + "\n".join(unpacked_texts)

def resolve_short_url(url, session):
    try:
        r = session.get(url, allow_redirects=True, timeout=15)
        new_url = r.url
        match = re.search(r'url=["\']?(https?://[^"\'>]+)', r.text, re.I)
        if match: new_url = match.group(1)
        return new_url
    except Exception: return url

def cari_link_video(html_text, target_url):
    html_text = unpack_js(html_text).replace('\\/', '/')
    for m in re.finditer(r'atob\s*\(\s*["\']([^"\']+)["\']\s*\)', html_text):
        try: html_text += " " + base64.b64decode(m.group(1)).decode('utf-8').replace('\\/', '/')
        except: pass
        
    raw_links = []
    raw_links.extend(re.findall(r'["\']((?:https?://[^"\'/]+)?/hlsplaylist\.php\?[^"\']+)["\']', html_text, re.I))
    raw_links.extend(re.findall(r'(https?://[a-zA-Z0-9.-]+\.cloudflarestorage\.com/[^"\'<>]+)', html_text))
    raw_links.extend(re.findall(r'(https?://[a-zA-Z0-9_.-]+googlevideo\.com/videoplayback[^"\'<>]+)', html_text))
    raw_links.extend(re.findall(r'(https?://[^"\'<>]+?\.(?:mp4|m3u8)[^"\'<>]*)', html_text, re.I))
    
    semua_link_ditemukan = []
    bad_exts = ['.png', '.jpg', '.jpeg', '.gif', '.svg', '.css', '.js', '.json', '.txt', '.vtt', '.srt']
    
    for l in raw_links:
        l_clean = bersihkan_link(l)
        if len(l_clean) < 20 or l_clean.count('/') < 3 or l_clean == bersihkan_link(target_url): continue
        if any(ext in l_clean.lower() for ext in bad_exts): continue
        
        is_video = False
        if '.mp4' in l_clean.lower() or '.m3u8' in l_clean.lower() or 'hlsplaylist.php' in l_clean.lower(): is_video = True
        elif 'googlevideo.com' in l_clean.lower() or 'cloudflarestorage' in l_clean.lower() or 'stordl' in l_clean.lower() or 'wibufile.com' in l_clean.lower(): is_video = True
        
        if is_video and l_clean not in semua_link_ditemukan: semua_link_ditemukan.append(l_clean)

    if not semua_link_ditemukan: return None, []
    best_link = semua_link_ditemukan[0]
    for l in semua_link_ditemukan:
        if any(vip in l for vip in ['cloudflarestorage', 'googlevideo.com', 'stor.halahgan.com/stream', 'wibufile', 'hlsplaylist.php']):
            best_link = l; break
    return best_link, semua_link_ditemukan

# ==========================================
# GUDANG SCRAPER VIP
# ==========================================
def tembus_gdriveplayer(url, session):
    session.headers.update({'Referer': 'https://gdriveplayer.to/', 'Accept': '*/*'})
    current_base = url
    try:
        r = session.get(url, timeout=15)
        html_text = r.text
        match_iframe = re.search(r'<iframe[^>]+src=["\']([^"\']+)["\']', html_text, re.I)
        if match_iframe and ('gdriveplayer' in match_iframe.group(1).lower() or 'player' in match_iframe.group(1).lower()):
            new_url = match_iframe.group(1)
            if new_url.startswith('//'): new_url = 'https:' + new_url
            elif not new_url.startswith('http'): new_url = urljoin(url, new_url)
            r = session.get(new_url, headers={'Referer': url}, timeout=15)
            html_text = r.text
            current_base = r.url

        html_unpacked = unpack_js(html_text).replace('\\/', '/')
        for m in re.finditer(r'atob\s*\(\s*["\']([^"\']+)["\']\s*\)', html_unpacked):
            try: html_unpacked += " " + base64.b64decode(m.group(1)).decode('utf-8')
            except: pass

        match_hls = re.search(r'HLS\s*=\s*["\']([^"\']+)["\']', html_unpacked, re.I)
        if match_hls:
            full_link = urljoin(current_base, match_hls.group(1))
            return bersihkan_link(full_link)

        pola_param = r'(?:file|src|url)(?:\s*:\s*|=)["\'](https?://[^"\']+)["\']'
        for m in re.finditer(pola_param, html_unpacked, re.I):
            link = bersihkan_link(m.group(1))
            if not any(ext in link.lower() for ext in ['.jpg', '.png', '.webp', '.vtt', '.srt', '.css', '.js']): return link

        pola_brutal = [
            r'(https?://[^"\'<>]+?stream\d+\.space[^"\'<>]*)',
            r'(https?://[a-zA-Z0-9_.-]+googlevideo\.com/videoplayback[^"\'<>]+)',
            r'(https?://[^"\'<>]+?\.m3u8[^"\'<>]*)',
            r'(https?://[^"\'<>]+?\.mp4[^"\'<>]*)'
        ]
        for pola in pola_brutal:
            match = re.search(pola, html_unpacked, re.I)
            if match: return bersihkan_link(match.group(1))
    except Exception: pass
    return None

def tembus_desustream(url, session):
    session.headers.update({'Referer': 'https://otakudesu.cloud/', 'Accept': '*/*'})
    current_base = url
    try:
        r = session.get(url, timeout=15)
        html_text = r.text
        if len(html_text) < 3000:
            match_iframe = re.search(r'<iframe[^>]+src=["\']([^"\']+)["\']', html_text, re.I)
            match_meta = re.search(r'url=["\']?([^"\'>]+)', html_text, re.I)
            new_url = match_iframe.group(1) if match_iframe else (match_meta.group(1) if match_meta else None)
            if new_url:
                if not new_url.startswith('http'): new_url = urljoin(url, new_url)
                r = session.get(new_url, headers={'Referer': url}, timeout=15)
                html_text = r.text
                current_base = r.url

        match_json = re.search(r'sources:\s*(\[.*?\])', html_text, re.DOTALL | re.I)
        if match_json:
            for m in re.finditer(r'file\s*:\s*["\']([^"\']+)["\']', match_json.group(1)): return bersihkan_link(m.group(1))

        html_unpacked = unpack_js(html_text).replace('\\/', '/')
        for m in re.finditer(r'atob\s*\(\s*["\']([^"\']+)["\']\s*\)', html_unpacked):
            try: html_unpacked += " " + base64.b64decode(m.group(1)).decode('utf-8')
            except: pass

        match_hls = re.search(r'HLS\s*=\s*["\']([^"\']+)["\']', html_unpacked, re.I)
        if match_hls: return bersihkan_link(urljoin(current_base, match_hls.group(1)))

        pola_param = r'(?:file|src|url)(?:\s*:\s*|=)["\'](https?://[^"\']+)["\']'
        for m in re.finditer(pola_param, html_unpacked, re.I):
            link = bersihkan_link(m.group(1))
            if not any(ext in link.lower() for ext in ['.jpg', '.png', '.webp', '.vtt', '.srt', '.css', '.js']): return link

        match_m3u8 = re.search(r'(https?://[^"\'<>]+?\.m3u8[^"\'<>]*)', html_unpacked, re.I)
        if match_m3u8: return bersihkan_link(match_m3u8.group(1))
        match_mp4 = re.search(r'(https?://[^"\'<>]+?\.mp4[^"\'<>]*)', html_unpacked, re.I)
        if match_mp4: return bersihkan_link(match_mp4.group(1))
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
            headers = {'Content-Type': 'application/x-www-form-urlencoded;charset=UTF-8', 'Referer': url, 'Origin': 'https://www.blogger.com'}
            payload = {"f.req": f'[[["WcwnYd","[\\"{token}\\",null,0]",null,"generic"]]]'}
            r = session.post("https://www.blogger.com/_/BloggerVideoPlayerUi/data/batchexecute?rpcids=WcwnYd&source-path=%2Fvideo.g&hl=id&rt=c", 
                             headers=headers, data=payload, timeout=15)
            for link in re.findall(r'(https?://[a-zA-Z0-9_.-]+googlevideo\.com/videoplayback[^"\'<>]+)', r.text.replace('\\/', '/')):
                semua_link.append(bersihkan_link(link))
            if semua_link: 
                unik = list(dict.fromkeys(semua_link))
                return unik 
    except Exception: pass
    return None

def tembus_wibufile(url, session):
    session.headers.update({'Referer': 'https://samehadaku.email/'})
    try:
        r = session.get(url, timeout=15)
        html_text = unpack_js(r.text).replace('\\/', '/')
        for m in re.finditer(r'atob\s*\(\s*["\']([^"\']+)["\']\s*\)', html_text):
            try: html_text += " " + base64.b64decode(m.group(1)).decode('utf-8').replace('\\/', '/')
            except: pass
        pola_brutal = [r'(https?://s\d+\.wibufile\.com/[^"\'<>]+)', r'(https?://[^"\'<>]+?\.(?:mp4|m3u8|mkv)[^"\'<>]*)', r'file\s*:\s*["\']([^"\']+)["\']']
        for pola in pola_brutal:
            for match in re.findall(pola, html_text, re.I):
                l_cl = bersihkan_link(match)
                if l_cl.startswith('/'): l_cl = urljoin(url, l_cl)
                if any(ext in l_cl.lower() for ext in ['.mp4', '.m3u8', '.mkv']) and ('wibufile' in l_cl.lower() or 'video' in l_cl.lower()): return l_cl
    except Exception: pass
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
                metadata_url = flashvars.get('metadataUrl')
            except: pass
        if not metadata_url:
            meta_match = re.search(r'metadataUrl["\']?\s*:\s*["\']([^"\']+)', html_text)
            if meta_match: metadata_url = meta_match.group(1)
        if metadata_url:
            metadata_url = unquote(metadata_url).replace('&amp;', '&')
            if not metadata_url.startswith('http'): metadata_url = 'https://ok.ru' + (metadata_url if metadata_url.startswith('/') else '/' + metadata_url)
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

def tembus_halahgan(url, session):
    try:
        parsed = urlparse(url)
        path_parts = [p for p in parsed.path.split('/') if p]
        vid_id = path_parts[-1] if path_parts else ''
        session.headers.update({'Authority': parsed.netloc, 'Accept': '*/*', 'Referer': url})
        
        if vid_id:
            api_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}?action=stream-url&id={vid_id}"
            r_api = session.get(api_url, timeout=10)
            if r_api.status_code == 200:
                try:
                    data = r_api.json()
                    if data.get('ok') and data.get('url'): return bersihkan_link(data['url'])
                except Exception: pass

        r = session.get(url, timeout=15, allow_redirects=True)
        if 'video' in r.headers.get('Content-Type', '').lower() or 'octet-stream' in r.headers.get('Content-Type', '').lower(): return bersihkan_link(r.url)
            
        html_text = r.text
        html_unpacked = unpack_js(html_text).replace('\\/', '/')
        gabungan = html_text + " " + html_unpacked + " " + unquote(html_unpacked)

        for match in re.finditer(r'(https?://stor\.halahgan\.com[^"\'<>]+)', gabungan, re.I):
            hasil = match.group(1)
            if '.mp4' in hasil.lower() or '.m3u8' in hasil.lower(): return bersihkan_link(hasil)
    except Exception: pass
    return None

def tembus_mitedrive(url, session, valid_referer):
    session.headers.update({'Referer': valid_referer, 'Accept': '*/*'})
    cek_url = url
    try:
        r_awal = session.get(url, timeout=15)
        html_awal = unpack_js(r_awal.text)
        
        pola_langsung = [
            r'<source[^>]+src=["\']([^"\']+)["\']',
            r'data-url=["\']([^"\']+)["\']',
            r'url=["\']([^"\']+)["\']'
        ]
        for pola in pola_langsung:
            for match in re.findall(pola, html_awal, re.I):
                link_asli = bersihkan_link(match)
                if any(ext in link_asli.lower() for ext in ['.mp4', '.m3u8', '.mkv']) and any(dom in link_asli.lower() for dom in ['halahgan', 'dondon', 'cloudflarestorage', 'googlevideo']):
                    return transmutasi_halahgan(link_asli)

        qs = parse_qs(urlparse(url).query)
        if 'id' in qs and len(qs['id'][0]) > 15:
            try:
                b64_str = qs['id'][0]
                pad = len(b64_str) % 4
                if pad: b64_str += '=' * (4 - pad)
                decoded = base64.b64decode(b64_str).decode('utf-8')
                if decoded.startswith('http'): 
                    cek_url = decoded
                    r_sec = session.get(cek_url, timeout=15)
                    html_text = unpack_js(r_sec.text)
                else:
                    html_text = html_awal
            except: 
                html_text = html_awal
        else:
            html_text = html_awal

        iframes = re.findall(r'<iframe[^>]+src=["\']([^"\']+)["\']', html_text, re.I)
        for iframe in iframes:
            if 'halahgan.com' in iframe.lower() or 'dondon.my.id' in iframe.lower():
                iframe_url = bersihkan_link(iframe)
                if iframe_url.startswith('//'): iframe_url = 'https:' + iframe_url
                hasil = tembus_halahgan(iframe_url, session)
                if hasil: return hasil

        for m in re.finditer(r'atob\s*\(\s*["\']([^"\']+)["\']\s*\)', html_text):
            try: html_text += " " + base64.b64decode(m.group(1)).decode('utf-8').replace('\\/', '/')
            except: pass
            
        vid_path = urlparse(cek_url).path
        if '/view/' in vid_path:
            embed_url = cek_url.replace('/view/', '/embed/')
            try:
                r_embed = session.get(embed_url, headers={'Referer': cek_url}, timeout=10)
                html_text += " " + unpack_js(r_embed.text)
            except: pass
            
        try:
            vid_id = vid_path.strip('/').split('/')[-1]
            dom_api = f"{urlparse(cek_url).scheme}://{urlparse(cek_url).netloc}"
            endpoints = [f"{dom_api}/api/source/{vid_id}", f"{dom_api}/source/{vid_id}", f"{dom_api}/api/video/{vid_id}"]
            for ep in endpoints:
                try:
                    r_get = session.get(ep, headers={'X-Requested-With':'XMLHttpRequest', 'Referer': cek_url}, timeout=5)
                    if 'application/json' in r_get.headers.get('Content-Type', ''):
                        html_text += " " + json.dumps(r_get.json())
                        
                    payload = {'r': valid_referer, 'd': dom_api.replace('https://', '')}
                    r_post = session.post(ep, headers={'X-Requested-With':'XMLHttpRequest', 'Referer': cek_url}, data=payload, timeout=5)
                    if 'application/json' in r_post.headers.get('Content-Type', ''):
                        json_data = r_post.json()
                        if 'data' in json_data:
                            if isinstance(json_data['data'], list):
                                for item in json_data['data']:
                                    if isinstance(item, dict) and 'file' in item: html_text += f' "{item["file"]}" '
                            elif isinstance(json_data['data'], str):
                                html_text += f' "{json_data["data"]}" '
                        for val in json_data.values():
                            if isinstance(val, str) and ('http' in val or '//' in val): html_text += f' "{val}" '
                except: pass
        except: pass

        pola_brutal = [
            r'(https?://stordl\.halahgan\.com/streaming/[^"\'<>]+)',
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
                if l_cl.startswith('/'): l_cl = urljoin(cek_url, l_cl)
                if any(bad in l_cl.lower() for bad in ['.png', '.jpg', '.css', '.js']): continue
                
                if any(ext in l_cl.lower() for ext in ['.mp4', '.m3u8', '.mkv', 'googlevideo', 'cloudflarestorage', 'dondon.my.id', 'halahgan.com']):
                    kandidat_url = transmutasi_halahgan(l_cl)
                    if 'halahgan.com' in kandidat_url.lower():
                        if 'stordl.halahgan.com/streaming' in kandidat_url.lower():
                            hasil = tembus_halahgan(kandidat_url, session)
                            if hasil: return hasil
                        else:
                            probe = session.get(kandidat_url, headers={'Range': 'bytes=0-10', 'Referer': valid_referer}, timeout=5)
                            if probe.status_code == 404:
                                continue
                    return kandidat_url 
    except Exception: pass
    return None

# ==========================================
# ENDPOINT PROXY GAMBAR (TEMBUS SSL RUSAK & FAST FAIL)
# ==========================================
@app.route('/api/image')
@app.route('/api/poster')
def api_poster():
    img_url = request.args.get('url', '')
    while '%25' in img_url or img_url.startswith('http%3A') or img_url.startswith('https%3A'):
        img_url = unquote(img_url)

    if not img_url: return "URL Kosong", 400

    try:
        headers = {
            'User-Agent': GLOBAL_UA,
            'Accept': 'image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8'
        }

        # KTP Referer agar server tidak marah
        if 'winbu' in img_url.lower():
            headers['Referer'] = 'https://winbu.net/'
        elif 'samehadaku' in img_url.lower():
            headers['Referer'] = 'https://samehadaku.email/'

        # KUNCI UTAMA: verify=False AKAN MENGABAIKAN ERROR SSL "Koneksi Anda tidak pribadi"
        # Timeout 3 detik agar kalau Winbu nge-hang, aplikasi kamu gak ikut lemot
        r = std_requests.get(img_url, headers=headers, timeout=3, verify=False)

        if r.status_code == 200:
            resp_headers = {'Cache-Control': 'public, max-age=86400', 'Access-Control-Allow-Origin': '*'}
            return Response(r.content, status=200, mimetype=r.headers.get('Content-Type', 'image/jpeg'), headers=resp_headers)
        else:
            return "Gambar tidak ditemukan", 404

    except Exception as e:
        print(f"  [⚠️ IMAGE PROXY] Gagal menembus Winbu: {img_url}")
        # Jangan pakai 500, kembalikan 404 agar HTML langsung otomatis pakai poster Anilist!
        return "Server lambat / Timeout", 404

# ==========================================
# ENDPOINT SCRAPE
# ==========================================
@app.route('/api/scrape', methods=['GET'])
def api_scrape():
    target_url = request.args.get('url', '')
    karcis_cookie = request.args.get('cookie', '')

    if 'link=' in target_url:
        parts = target_url.split('link=', 1)
        safe_base64 = parts[1].replace(' ', '%2B').replace('+', '%2B')
        target_url = parts[0] + 'link=' + safe_base64

    while '%25' in target_url or target_url.startswith('http%3A') or target_url.startswith('https%3A'):
        target_url = unquote(target_url)
        
    referer_sakti = 'https://nimegami.id/'
    if 'samehadaku' in target_url.lower() or 'wibufile' in target_url.lower(): referer_sakti = 'https://samehadaku.email/'
    elif 'berkasdrive' in target_url.lower() or 'mitedrive' in target_url.lower(): referer_sakti = 'https://dl.berkasdrive.com/'

    # 🚀 CEK SMART CACHE
    cached_data = get_cache(target_url)
    if cached_data:
        print(f"\n  [⚡ CACHE HIT] Menggunakan memori tanpa scrape ulang untuk: {target_url[:60]}...")
        return jsonify({"status": "success", "url": cached_data['best'], "referer": referer_sakti, "all_links": cached_data['all'], "need_proxy": cached_data['need_px']})

    print(f"\n=======================================================")
    print(f"📡 [MENGANALISIS TARGET Awal] : {target_url[:80]}...")
    
    if not target_url: return jsonify({"status": "error", "message": "URL kosong"}), 400
    
    decode_url = target_url
    try:
        qs = parse_qs(urlparse(target_url).query)
        if 'url' in qs and ('http' in qs['url'][0] or 'https' in qs['url'][0]):
            decode_url = qs['url'][0].replace('https:/', 'https://') if qs['url'][0].startswith('https:/') and not qs['url'][0].startswith('https://') else qs['url'][0]
        elif 'id' in qs and len(qs['id'][0]) > 20 and ' ' not in qs['id'][0]:
            decoded = base64.b64decode(qs['id'][0]).decode('utf-8')
            if decoded.startswith('http'): 
                if 'mitedrive' not in decoded.lower() and 'berkasdrive' not in target_url.lower(): decode_url = decoded
    except: pass
    
    if any(blacklisted in decode_url.lower() for blacklisted in ['mega.nz', 'abyssplayer.com', 'awstream', 'idocdn']):
        return jsonify({"status": "error", "message": "JAUH-JAUH SANA! Server Blacklist!", "all_links": []}), 400
        
    session = create_op_session()
    session.headers.update({'Referer': referer_sakti})
    if karcis_cookie: session.headers.update({'Cookie': karcis_cookie})
    if 'short.icu' in decode_url.lower() or 'bit.ly' in decode_url.lower(): decode_url = resolve_short_url(decode_url, session)
    
    target_lower = decode_url.lower()
    is_embed_or_wrapper = any(x in target_lower for x in ['embed', 'api.', ':9004', '.php', '?id=', '/streaming/', '/view/', 'blogger.com/video.g', 'desustream', 'desudrive'])
    is_direct_cdn = bool(re.search(r's\d+\.wibufile\.com', target_lower))
    
    if ('.mp4' in target_lower or '.m3u8' in target_lower or is_direct_cdn) and not is_embed_or_wrapper:
        final_url = transmutasi_halahgan(bersihkan_link(decode_url))
        return jsonify({"status": "success", "url": final_url, "referer": referer_sakti, "all_links": [final_url], "need_proxy": True})
    
    mp4_url = None
    all_links_found = []
    
    try:
        if 'wibufile' in target_lower:
            mp4_url = tembus_wibufile(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        elif 'gdriveplayer' in target_lower:
            mp4_url = tembus_gdriveplayer(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        elif 'desustream' in target_lower or 'desudrive' in target_lower:
            mp4_url = tembus_desustream(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        elif 'yourupload.com' in target_lower:
            mp4_url = tembus_yourupload(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        elif any(x in target_lower for x in ['vidhide', 'callistanise']):
            mp4_url = tembus_vidhide(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        elif 'filedon' in target_lower:
            mp4_url = tembus_filedon(decode_url, session, referer_sakti)
            if mp4_url: all_links_found.append(mp4_url)
        elif 'blogger.com/video.g' in target_lower:
            hasil_blogger = tembus_blogger(decode_url, session)
            if isinstance(hasil_blogger, list) and hasil_blogger:
                mp4_url = hasil_blogger[-1] 
                all_links_found.extend(hasil_blogger)
            elif hasil_blogger:
                mp4_url = hasil_blogger
                all_links_found.append(mp4_url)
        elif any(x in target_lower for x in ['mitedrive', 'berkasdrive']) or 'berkasdrive' in target_url.lower():
            mp4_url = tembus_mitedrive(target_url, session, referer_sakti)
            if mp4_url: all_links_found.append(mp4_url)
        elif 'ok.ru' in target_lower:
            mp4_url = tembus_okru(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        elif any(x in target_lower for x in ['dailymotion.com', 'dai.ly']):
            mp4_url = tembus_dailymotion(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        elif 'krakenfiles.com' in target_lower:
            mp4_url = tembus_krakenfiles(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)
        elif 'stordl.halahgan.com' in target_lower:
            mp4_url = tembus_halahgan(decode_url, session)
            if mp4_url: all_links_found.append(mp4_url)

        if not mp4_url:
            r = session.get(decode_url, allow_redirects=True, timeout=15)
            if 'video' in r.headers.get('Content-Type', '').lower() or 'octet-stream' in r.headers.get('Content-Type', '').lower():
                mp4_url = r.url; all_links_found.append(r.url)
            else:
                mp4_url, bedah_links = cari_link_video(r.text, r.url)
                all_links_found.extend(bedah_links)

        if mp4_url: 
            final_mp4 = bersihkan_link(transmutasi_halahgan(mp4_url))
            
            if 'halahgan.com' in final_mp4.lower() and 'stordl.halahgan.com/streaming' not in final_mp4.lower():
                try:
                    probe_headers = {'User-Agent': GLOBAL_UA, 'Referer': referer_sakti, 'Range': 'bytes=0-10'}
                    probe = session.get(final_mp4, headers=probe_headers, timeout=5)
                    if probe.status_code == 404:
                        if '/public/' in final_mp4:
                            coba_storage = final_mp4.replace('/public/', '/storage/')
                            probe_s = session.get(coba_storage, headers=probe_headers, timeout=5)
                            if probe_s.status_code < 400: final_mp4 = coba_storage; probe.status_code = probe_s.status_code

                        if probe.status_code == 404:
                            parsed_url = urlparse(final_mp4)
                            path_parts = parsed_url.path.split('/')
                            if path_parts:
                                filename = path_parts[-1]
                                clean_filename = re.sub(r'(%5B|%5D|%28|%29|\[|\]|\(|\))', '', filename, flags=re.IGNORECASE)
                                path_parts[-1] = clean_filename; new_path = '/'.join(path_parts)
                                stripped_mp4 = f"{parsed_url.scheme}://{parsed_url.netloc}{new_path}{'?' + parsed_url.query if parsed_url.query else ''}"
                                probe2 = session.get(stripped_mp4, headers=probe_headers, timeout=5)
                                if probe2.status_code < 400: final_mp4 = stripped_mp4
                except Exception: pass

            need_px = True
            if 'hlsplaylist.php' in final_mp4.lower() or 'gdriveplayer' in final_mp4.lower() or 'stream121' in final_mp4.lower() or 'desustream' in final_mp4.lower():
                need_px = False
                
            set_cache(target_url, {'best': final_mp4, 'all': list(dict.fromkeys(all_links_found)), 'need_px': need_px})
                
            return jsonify({"status": "success", "url": final_mp4, "referer": referer_sakti, "all_links": list(dict.fromkeys(all_links_found)), "need_proxy": need_px})
        
        return jsonify({"status": "error", "message": "ZONK - Gagal membedah website", "all_links": []}), 404
    except Exception as e: 
        return jsonify({"status": "error", "message": str(e), "all_links": []}), 500

# ==========================================
# ENDPOINT PROXY STREAMING NGEBUT
# ==========================================
@app.route('/api/stream')
@app.route('/api/proxy')
def api_proxy():
    video_url = request.args.get('url', '')
    ref_asli = request.args.get('referer', '')
    karcis_cookie = request.args.get('cookie', '')
    
    if 'link=' in video_url:
        parts = video_url.split('link=', 1)
        safe_base64 = parts[1].replace(' ', '%2B').replace('+', '%2B')
        video_url = parts[0] + 'link=' + safe_base64
        
    while '%25' in video_url or video_url.startswith('http%3A') or video_url.startswith('https%3A'):
        video_url = unquote(video_url)
    
    if not video_url: return "URL kosong", 400
    if any(bad in video_url.lower() for bad in ['mega.nz', 'abyssplayer.com', 'awstream', 'idocdn']): return "Server Blacklist Terdeteksi!", 403

    if 'X-Amz' not in video_url and 'expire=' not in video_url:
        for key, value in request.args.items():
            if key not in ['url', 'referer', 'cookie'] and f"{key}=" not in video_url: video_url += f"&{key}={value}"
            
    video_url = bersihkan_link(video_url)
    video_url = transmutasi_halahgan(video_url)
    if 'stor.halahgan.com/dl/' in video_url: video_url = video_url.replace('/dl/', '/stream/')
    
    perlu_dicegat = any(x in video_url.lower() for x in ['.php', '/streaming/', '?id=', '/view/', 'dlgan.space', 'wibufile.com/embed', 'api.wibufile.com', 'blogger.com/video.g', 'filedon', 'mitedrive', 'berkasdrive', 'yourupload.com/embed', 'vidhidepro.com/v/', 'callistanise.com/v/', 'ok.ru/videoembed', 'dailymotion.com/player', 'krakenfiles.com/embed-video', 'gdriveplayer.to/embed', 'desustream', 'desudrive'])
    
    if 'googlevideo.com' in video_url.lower() or 'cloudflarestorage' in video_url.lower() or 'googleusercontent.com' in video_url.lower() or 'hlsplaylist.php' in video_url.lower(): 
        perlu_dicegat = False

    if perlu_dicegat:
        cached_data = get_cache(video_url)
        if cached_data:
            real_mp4 = cached_data['best']
            cek_url = video_url
        else:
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
            elif 'gdriveplayer' in cek_url.lower() and 'embed' in cek_url.lower(): real_mp4 = tembus_gdriveplayer(cek_url, session)
            elif 'desustream' in cek_url.lower() or 'desudrive' in cek_url.lower(): real_mp4 = tembus_desustream(cek_url, session)
            elif 'filedon' in cek_url.lower(): real_mp4 = tembus_filedon(cek_url, session, ref_asli if ref_asli else 'https://nimegami.id/')
            elif 'yourupload.com' in cek_url.lower(): real_mp4 = tembus_yourupload(cek_url, session)
            elif any(x in cek_url.lower() for x in ['vidhide', 'callistanise']): real_mp4 = tembus_vidhide(cek_url, session)
            elif 'blogger.com/video.g' in cek_url.lower(): 
                hasil = tembus_blogger(cek_url, session)
                if isinstance(hasil, list) and hasil: real_mp4 = hasil[-1]
                elif hasil: real_mp4 = hasil
            elif any(x in cek_url.lower() for x in ['mitedrive', 'berkasdrive']) or 'berkasdrive' in video_url.lower(): 
                real_mp4 = tembus_mitedrive(video_url, session, ref_asli if ref_asli else 'https://dl.berkasdrive.com/')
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
                real_mp4 = bersihkan_link(real_mp4)
                real_mp4 = transmutasi_halahgan(real_mp4)
                set_cache(video_url, {'best': real_mp4, 'all': [real_mp4], 'need_px': True})
            else: 
                return "ZONK - Gagal Intercept Webpage", 404

        video_url = real_mp4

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
    elif 'gdriveplayer' in url_lower or 'stream121' in url_lower or 'hlsplaylist.php' in url_lower: ref_sakti = 'https://gdriveplayer.to/'
    elif 'desustream' in url_lower or 'desudrive' in url_lower: ref_sakti = 'https://otakudesu.cloud/'
    elif ref_asli: ref_sakti = ref_asli
    
    headers = {'User-Agent': GLOBAL_UA, 'Referer': ref_sakti, 'Origin': ref_sakti.rstrip('/'), 'Connection': 'keep-alive'}
    if 'halahgan' in url_lower: headers.update({'Authority': 'stor.halahgan.com', 'Sec-Fetch-Dest': 'video', 'Sec-Fetch-Mode': 'no-cors', 'Sec-Fetch-Site': 'same-site'})
    if karcis_cookie: headers['Cookie'] = karcis_cookie
    
    req_range = request.headers.get('Range')
    if req_range and not ('.m3u8' in url_lower or 'mpegurl' in url_lower or 'hlsplaylist.php' in url_lower):
        headers['Range'] = req_range
        
    try:
        r = STD_SESSION.get(video_url, headers=headers, stream=True, allow_redirects=True, verify=False, timeout=7)
        if r.status_code >= 400:
            cffi_sess = create_op_session()
            if karcis_cookie: cffi_sess.headers.update({'Cookie': karcis_cookie})
            r = cffi_sess.get(video_url, headers=headers, stream=True, allow_redirects=True, timeout=15)
            
        if r.status_code == 404 and 'halahgan.com' in video_url.lower():
            if '/public/' in video_url:
                coba_storage = video_url.replace('/public/', '/storage/')
                r_s = STD_SESSION.get(coba_storage, headers=headers, stream=True, allow_redirects=True, verify=False, timeout=7)
                if r_s.status_code < 400: r = r_s; video_url = coba_storage
                    
        if r.status_code >= 400: return f"Gudang memblokir proxy (Code: {r.status_code})", r.status_code

        content_type = r.headers.get('Content-Type', '').lower()
        is_playlist = False
        if 'mpegurl' in content_type or 'application/x-mpegurl' in content_type: is_playlist = True
        elif '.m3u8' in video_url.split('?')[0].lower() or 'hlsplaylist' in video_url.lower():
            if 'video/mp2t' not in content_type and 'octet-stream' not in content_type and 'video/mp4' not in content_type: is_playlist = True

        if is_playlist:
            lines = r.text.splitlines()
            rewritten_lines = []
            def fix_m3u8_uri(uri):
                if uri.startswith('//'): return 'https:' + uri
                if uri.startswith('http'): return uri
                if re.match(r'^[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}/', uri): return 'https://' + uri
                return urljoin(video_url, uri)
            for line in lines:
                line = line.strip()
                if not line: continue
                if line.startswith('#'):
                    if 'URI="' in line:
                        def replacer(match):
                            uri = fix_m3u8_uri(match.group(1))
                            return f'URI="/api/proxy?url={quote(uri, safe="")}&referer={quote(ref_sakti, safe="")}&cookie={quote(karcis_cookie, safe="")}"'
                        line = re.sub(r'URI="([^"]+)"', replacer, line)
                    rewritten_lines.append(line)
                else:
                    abs_uri = fix_m3u8_uri(line)
                    rewritten_lines.append(f"/api/proxy?url={quote(abs_uri, safe='')}&referer={quote(ref_sakti, safe='')}&cookie={quote(karcis_cookie, safe='')}")
            return Response("\n".join(rewritten_lines), status=200, headers={'Content-Type': 'application/vnd.apple.mpegurl', 'Access-Control-Allow-Origin': '*'})
            
        def generate():
            try:
                for chunk in r.iter_content(chunk_size=131072): 
                    if chunk: yield chunk
            except GeneratorExit: 
                r.close()
                
        resp_headers = {'Access-Control-Allow-Origin': '*', 'Accept-Ranges': 'bytes'}
        for h in ['Content-Type', 'Content-Length', 'Content-Range']:
            if h in r.headers: resp_headers[h] = r.headers[h]
        if 'Content-Type' not in resp_headers: resp_headers['Content-Type'] = 'video/mp4'
            
        return Response(stream_with_context(generate()), status=r.status_code, headers=resp_headers, direct_passthrough=True)
    except Exception as e: 
        return str(e), 500

if __name__ == '__main__':
    print("==================================================================")
    print("🚀 PYTHON HYBRID STREAMER (V84 - COMPLETE FAST-FAIL PROXY)        ")
    print("==================================================================")
    port = int(os.environ.get("PORT", 3001))
    app.run(host='0.0.0.0', port=port, debug=False, threaded=True)
