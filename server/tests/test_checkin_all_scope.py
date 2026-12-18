"""批量签到（`POST /api/accounts/checkin-all`）的统计口径。

## 钉住的问题

2026-12-16 起国际版也有每日签到（`/billing/meter/daily-checkin`，+25 积分/天），
批量签到必须把它**算进 total 分母并真的发请求**。旧口径把国际版当「无签到
体系」跳过（`code=-2`），会让国际版账号永远拿不到每日积分。

跳过的账号（`skip_tasks` 显式排除）仍用 `skipped` 单独报出来，不占分母。
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from server import config  # noqa: E402

CN_UID = 'aaaa1111-0000-0000-0000-000000000001'
CN2_UID = 'aaaa1111-0000-0000-0000-000000000002'
GL_UID = 'bbbb2222-0000-0000-0000-000000000001'


def _acc(file: str, uid: str, nickname: str) -> dict:
    return {'file': file, 'uid': uid, 'nickname': nickname}


def _raw(uid: str, realm: str) -> dict:
    return {
        'auth': {
            'accessToken': 'AT',
            'domain': 'www.workbuddy.ai' if realm == 'global' else 'www.codebuddy.cn',
            'realm': realm,
        },
        'account': {'uid': uid, 'enterpriseId': ''},
        'device_token': 'dt',
    }


class CheckinAllScopeTest(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig = (config.AUTH_DIR, config.DB_PATH, config.USERS_FILE)
        root = Path(self._tmp.name)
        config.AUTH_DIR = root / 'auths'
        config.DB_PATH = root / 'm.db'
        config.USERS_FILE = root / 'users.json'

        from server import db
        db._conn = None
        db.connect()
        self._db = db

        from server import security
        security.save_users({'secret': 'S', 'users': [
            {'username': 'admin', 'role': 'admin', 'pwd_hash': security.make_hash('p')}],
            'api_keys': []})

        from fastapi.testclient import TestClient
        from server.main import app
        self.c = TestClient(app)
        self.assertEqual(
            self.c.post('/api/login',
                        json={'username': 'admin', 'password': 'p'}).status_code, 200)

    def tearDown(self) -> None:
        if self._db._conn is not None:
            self._db._conn.close()
        self._db._conn = None
        config.AUTH_DIR, config.DB_PATH, config.USERS_FILE = self._orig
        self._tmp.cleanup()

    def _run(self, accounts: list, realm_by_uid: dict) -> dict:
        """跑一次批量签到，出站请求全部换成本地桩。"""
        from server.services import realm, tencent, wb2api

        uid_by_file = {a['file']: a['uid'] for a in accounts}

        def _read(f: str, auth_dir=None) -> dict:
            uid = uid_by_file[f]
            return _raw(uid, realm_by_uid[uid])

        checkin = mock.AsyncMock(return_value=(0, 'ok'))
        # 逃生门（global.enabled）的默认值取决于运行环境的 config.json，
        # 显式打开才能确定性地走到「国际版」分支
        with mock.patch.object(realm, '_read_global_config',
                               return_value={'enabled': True, 'chat_base': '',
                                             'billing_base': ''}), \
             mock.patch.object(realm, 'invalidate'), \
             mock.patch.object(wb2api, 'list_auth_accounts', return_value=accounts), \
             mock.patch.object(wb2api, 'read_account_file', side_effect=_read), \
             mock.patch.object(tencent, 'checkin', checkin):
            r = self.c.post('/api/accounts/checkin-all')
        self.assertEqual(r.status_code, 200, r.text)
        out = r.json()
        out['__checkin_calls'] = checkin.call_count
        return out

    def test_global_account_included_in_denominator(self) -> None:
        """2 个国内 + 1 个国际 → 3/3 成功，国际版也真的发签到请求。"""
        accounts = [_acc('workbuddy-a.json', CN_UID, '甲'),
                    _acc('workbuddy-b.json', CN2_UID, '乙'),
                    _acc('workbuddy-g.json', GL_UID, '国际号')]
        out = self._run(accounts, {CN_UID: 'cn', CN2_UID: 'cn', GL_UID: 'global'})

        self.assertEqual(out['total'], 3, '国际版账号现在也可签到，应计入分母')
        self.assertEqual(out['succeeded'], 3)
        self.assertEqual(out['skipped'], 0)
        self.assertEqual(out['__checkin_calls'], 3,
                         '国际版账号应发签到请求（daily-checkin）')

    def test_global_account_result_is_success_not_skipped(self) -> None:
        """逐条结果里国际版是成功，不再是 -2「已跳过」。"""
        accounts = [_acc('workbuddy-a.json', CN_UID, '甲'),
                    _acc('workbuddy-g.json', GL_UID, '国际号')]
        out = self._run(accounts, {CN_UID: 'cn', GL_UID: 'global'})

        by_nick = {r['nickname']: r for r in out['results']}
        self.assertTrue(by_nick['甲']['ok'])
        self.assertTrue(by_nick['国际号']['ok'])
        self.assertFalse(by_nick['国际号'].get('skipped'))

    def test_all_global_all_checked(self) -> None:
        """整池都是国际版 → 全部发起签到。"""
        accounts = [_acc('workbuddy-g.json', GL_UID, '国际号')]
        out = self._run(accounts, {GL_UID: 'global'})

        self.assertEqual(out['total'], 1)
        self.assertEqual(out['succeeded'], 1)
        self.assertEqual(out['skipped'], 0)

    def test_cn_only_unchanged(self) -> None:
        """全是国内版时口径不变（回归保护）。"""
        accounts = [_acc('workbuddy-a.json', CN_UID, '甲'),
                    _acc('workbuddy-b.json', CN2_UID, '乙')]
        out = self._run(accounts, {CN_UID: 'cn', CN2_UID: 'cn'})

        self.assertEqual(out['total'], 2)
        self.assertEqual(out['succeeded'], 2)
        self.assertEqual(out['skipped'], 0)


if __name__ == '__main__':
    unittest.main()
