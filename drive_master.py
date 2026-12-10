#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""أرشفة الماستر على درايف قبل الرفع على يوتيوب — ES-029 / تامر.

القاعدة: مفيش فيديو يدخل طابور النشر من غير ماستر محفوظ.
بيشتغل بالتوكن الموجود فى ~/.vault/drive-master-oauth (refresh token بصلاحية drive.file).

الاستخدام:
  python3 drive_master.py <master.mp4> [--folder FOLDER_ID] [--dry-run]

بيمسح: md5 + sha256 + الحجم + المدة، يرفع resumable على الدرايف، يطابق الـmd5
على السيرفر بعد الرفع، ويكتب سجل JSON جنب الملف: <master>.master.json
لو الرفع فشل أو الـmd5 مش مطابق بيرجع بكود خروج 1 — والبايبلاين لازم يتوقف.
"""
import hashlib, json, os, sys, urllib.request, urllib.parse, urllib.error

VAULT = os.path.expanduser('~/.vault')
TOKEN_DIR = os.path.join(VAULT, 'drive-master-oauth')
FOLDER_DEFAULT = '1ATSIJDq7nYvO9J6nX3E4nN65UE5yMJPW'   # Elaswany Studios — Masters


def _read(name):
    p = os.path.join(TOKEN_DIR, name)
    return open(p).read().strip() if os.path.exists(p) else None


def access_token():
    cid, csec, rt = _read('username'), _read('password'), _read('refresh_token')
    if not (cid and csec and rt):
        raise SystemExit('لا يوجد توكن درايف فى %s (محتاج username + password + refresh_token)' % TOKEN_DIR)
    body = urllib.parse.urlencode({'client_id': cid, 'client_secret': csec,
                                   'refresh_token': rt, 'grant_type': 'refresh_token'}).encode()
    req = urllib.request.Request('https://oauth2.googleapis.com/token', data=body)
    return json.loads(urllib.request.urlopen(req, timeout=60).read())['access_token']


def digests(path, chunk=1 << 20):
    md5, sha = hashlib.md5(), hashlib.sha256()
    size = 0
    with open(path, 'rb') as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            size += len(b)
            md5.update(b)
            sha.update(b)
    return size, md5.hexdigest(), sha.hexdigest()


def upload(path, folder, token, name=None):
    name = name or os.path.basename(path)
    size = os.path.getsize(path)
    meta = {'name': name, 'parents': [folder]}
    init = urllib.request.Request(
        'https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,name,md5Checksum,size,webViewLink',
        data=json.dumps(meta).encode(),
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json; charset=UTF-8',
                 'X-Upload-Content-Type': 'video/mp4', 'X-Upload-Content-Length': str(size)})
    loc = urllib.request.urlopen(init, timeout=120).headers['Location']
    with open(path, 'rb') as f:
        put = urllib.request.Request(loc, data=f, method='PUT',
                                     headers={'Content-Type': 'video/mp4', 'Content-Length': str(size)})
        return json.loads(urllib.request.urlopen(put, timeout=1800).read())


def main():
    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    dry = '--dry-run' in sys.argv
    if not args:
        raise SystemExit(__doc__)
    path = args[0]
    folder = FOLDER_DEFAULT
    if '--folder' in sys.argv:
        folder = sys.argv[sys.argv.index('--folder') + 1]
    size, md5, sha = digests(path)
    rec = {'file': os.path.basename(path), 'bytes': size, 'md5': md5, 'sha256': sha, 'folder': folder}
    print(json.dumps(rec, ensure_ascii=False))
    if dry:
        print('dry run: لا رفع')
        return 0
    res = upload(path, folder, access_token())
    rec.update({'drive_id': res.get('id'), 'drive_md5': res.get('md5Checksum'),
                'drive_size': res.get('size'), 'link': res.get('webViewLink')})
    ok = res.get('md5Checksum') == md5
    rec['verified'] = ok
    json.dump(rec, open(path + '.master.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    print(json.dumps(rec, ensure_ascii=False))
    if not ok:
        print('FAILED: md5 على الدرايف مش مطابق — البايبلاين لازم يتوقف', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
