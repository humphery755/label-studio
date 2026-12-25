"""无组织用户的登录与准入：IAM 下无组织是合法状态，登录不得 500。

上游登录视图假设人人有组织（Organization.find_by_user 对无成员资格用户抛
ValueError）；IAM 引入 no_organization 准入分支后，该假设不再成立。
"""

from django.test import TestCase

from users.tests.factories import UserFactory


class NoOrganizationLoginTests(TestCase):
    def test_login_succeeds_for_user_without_membership(self) -> None:
        """无组织用户登录应 302（而非 500），随后访问页面看到未加入组织提示。"""
        user = UserFactory()

        response = self.client.post(
            '/user/login/',
            {'email': user.email, 'password': 'testpassword', 'persist_session': True},
        )

        self.assertEqual(response.status_code, 302, response.content[:300])

        response = self.client.get('/projects/')
        self.assertEqual(response.status_code, 403)
        self.assertContains(response, '账号尚未加入任何组织', status_code=403)
