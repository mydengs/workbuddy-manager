#!/usr/bin/env python3
"""给 workbuddy-manager 的所有密钥补齐模型白名单条目。

背景：密钥的 `models` 白名单是**按密钥独立**的运行时数据（存 manager.db 的
api_keys.models 列），不在代码里。面板「模型中心 / 测试台」走管理员会话、
不受白名单约束，所以会出现「测试台能聊、密钥 API 报 model_not_allowed」——
原因就是该密钥的白名单没放行这个模型。

用法：
    python3 deploy/add-key-models.py \
        --base http://127.0.0.1:39537 \
        --user admin --password '你的密码' \
        --models global:deepseek-v4.1-flash global:deepseek-v4.1-flash-sg

    # 只加某一个 key
    python3 deploy/add-key-models.py --base ... --key-id 1 --models global:xxx

    # 只看差异不写入
    python3 deploy/add-key-models.py --base ... --models global:xxx --dry-run

注意：
- 只做「追加」，不删除既有条目；密钥白名单为空表示「不限制」，这类密钥会被跳过。
- 模型名要带域前缀（global: / cn:），与 /v1/models 返回的 id 一致；
  global 前缀不能省，否则会被路由到国内账号池。
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from http.cookiejar import CookieJar


def make_opener() -> urllib.request.OpenerDirector:
    jar = CookieJar()
    return urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))


def call(opener, method: str, url: str, body: dict | None = None) -> dict:
    data = json.dumps(body, ensure_ascii=False).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header('Content-Type', 'application/json')
    try:
        with opener.open(req, timeout=30) as resp:
            raw = resp.read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode('utf-8', 'replace')
        print(f'[错误] {method} {url} -> HTTP {exc.code}: {raw[:300]}', file=sys.stderr)
        raise SystemExit(1)
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        print(f'[错误] {method} {url} 返回非 JSON: {raw[:200]}', file=sys.stderr)
        raise SystemExit(1)


def main() -> int:
    ap = argparse.ArgumentParser(description='给 workbuddy-manager 密钥补齐模型白名单')
    ap.add_argument('--base', default='http://127.0.0.1:39537', help='管理端地址')
    ap.add_argument('--user', default='admin', help='管理员用户名')
    ap.add_argument('--password', required=True, help='管理员密码')
    ap.add_argument('--key-id', type=int, default=None, help='只处理指定密钥 id（默认全部）')
    ap.add_argument('--models', nargs='+', required=True, help='要补齐的模型 id（带 global:/cn: 前缀）')
    ap.add_argument('--dry-run', action='store_true', help='只打印差异，不写入')
    args = ap.parse_args()

    base = args.base.rstrip('/')
    opener = make_opener()

    login = call(opener, 'POST', f'{base}/api/login',
                 {'username': args.user, 'password': args.password})
    if not login.get('ok'):
        print(f'[错误] 登录失败: {login}', file=sys.stderr)
        return 1

    resp = call(opener, 'GET', f'{base}/api/keys')
    keys = resp if isinstance(resp, list) else resp.get('keys', [])
    if not keys:
        print('[信息] 没有密钥，跳过')
        return 0

    changed = 0
    for key in keys:
        kid = key.get('id')
        name = key.get('name') or ''
        prefix = key.get('prefix') or ''
        if args.key_id is not None and kid != args.key_id:
            continue
        models = list(key.get('models') or [])
        if not models:
            print(f'[跳过] key#{kid} {name} ({prefix}…) 白名单为空 = 不限制模型')
            continue
        missing = [m for m in args.models if m not in models]
        if not missing:
            print(f'[无变化] key#{kid} {name} ({prefix}…) 已包含目标模型')
            continue
        if args.dry_run:
            print(f'[dry-run] key#{kid} {name} ({prefix}…) 将追加: {missing}')
            continue
        models.extend(missing)
        out = call(opener, 'PATCH', f'{base}/api/keys/{kid}', {'models': models})
        now = out.get('models') or [] if isinstance(out, dict) else models
        print(f'[已更新] key#{kid} {name} ({prefix}…) 追加 {missing}，当前共 {len(now)} 个模型')
        changed += 1

    print(f'[完成] 处理 {len(keys)} 个密钥，修改 {changed} 个')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
