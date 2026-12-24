"""跨租户隔离回归：B 组织管理员访问 A 组织对象必须 403/404，A 组织管理员不受误伤。"""

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

from data_import.models import FileUpload
from io_storages.s3.models import S3ImportStorage
from ml.models import MLBackend
from organizations.tests.factories import OrganizationFactory
from projects.tests.factories import ProjectFactory
from rest_framework.test import APITestCase
from tasks.tests.factories import AnnotationDraftFactory, AnnotationFactory, PredictionFactory, TaskFactory
from users.models import User
from users.tests.factories import UserFactory


class CrossTenantIsolationTests(APITestCase):
    def setUp(self) -> None:
        self.a_org = OrganizationFactory()
        self.b_org = OrganizationFactory()
        self.a_admin = UserFactory(active_organization=self.a_org)
        self.b_admin = UserFactory(active_organization=self.b_org)

        self.project = ProjectFactory(organization=self.a_org)
        self.task = TaskFactory(project=self.project)
        self.annotation = AnnotationFactory(task=self.task, project=self.project, completed_by=self.a_admin)
        self.draft = AnnotationDraftFactory(task=self.task, user=self.a_admin)
        self.prediction = PredictionFactory(task=self.task, project=self.project)
        self.ml_backend = MLBackend.objects.create(project=self.project, url='http://ml.example.test', title='ml')
        self.file_upload = FileUpload.objects.create(
            user=self.a_admin, project=self.project, file='upload/cohort-file.txt'
        )
        self.storage = S3ImportStorage.objects.create(
            project=self.project, title='s3 source', bucket='pytest-s3-images'
        )

    def _endpoints(self) -> list[tuple[str, str, str, str | None, int]]:
        """(名称, 方法, URL, JSON 请求体, A 组织管理员预期状态码)。"""
        import_predictions = [{'task': self.task.pk, 'result': [], 'model_version': 'cross-tenant'}]
        return [
            ('task detail', 'get', f'/api/tasks/{self.task.pk}/', None, 200),
            ('task annotations', 'get', f'/api/tasks/{self.task.pk}/annotations/', None, 200),
            ('annotation patch', 'patch', f'/api/annotations/{self.annotation.pk}/', json.dumps({'result': []}), 200),
            ('task drafts', 'get', f'/api/tasks/{self.task.pk}/drafts', None, 200),
            ('draft detail', 'get', f'/api/drafts/{self.draft.pk}/', None, 200),
            ('prediction detail', 'get', f'/api/predictions/{self.prediction.pk}/', None, 200),
            ('ml backend detail', 'get', f'/api/ml/{self.ml_backend.pk}', None, 200),
            ('ml backend versions', 'get', f'/api/ml/{self.ml_backend.pk}/versions', None, 200),
            (
                'project import',
                'post',
                f'/api/projects/{self.project.pk}/import',
                json.dumps({'data': {'text': 'cross tenant'}}),
                201,
            ),
            (
                'project import predictions',
                'post',
                f'/api/projects/{self.project.pk}/import/predictions',
                json.dumps(import_predictions),
                201,
            ),
            ('file upload detail', 'get', f'/api/import/file-upload/{self.file_upload.pk}', None, 200),
            ('s3 storage detail', 'get', f'/api/storages/s3/{self.storage.pk}', None, 200),
            ('s3 storage sync', 'post', f'/api/storages/s3/{self.storage.pk}/sync', None, 200),
        ]

    def _request(self, user: User, method: str, url: str, payload: str | None = None) -> Any:
        self.client.force_authenticate(user=user)
        if payload is None:
            return getattr(self.client, method)(url)
        return getattr(self.client, method)(url, data=payload, content_type='application/json')

    def test_b_org_admin_is_denied_everywhere(self) -> None:
        with (
            patch.object(MLBackend, 'update_state', return_value=None),
            patch.object(
                MLBackend,
                'get_versions',
                return_value=SimpleNamespace(status_code=200, response={'versions': ['v1']}),
            ),
            patch.object(S3ImportStorage, 'validate_connection', return_value=None),
            patch.object(S3ImportStorage, 'sync', return_value=None),
        ):
            for label, method, url, payload, _expected in self._endpoints():
                with self.subTest(endpoint=label):
                    response = self._request(self.b_admin, method, url, payload)
                    self.assertIn(
                        response.status_code,
                        (403, 404),
                        f'{label}: B 组织管理员应被拒绝，实际 {response.status_code}: {response.content[:200]!r}',
                    )

    def test_a_org_admin_is_not_blocked(self) -> None:
        with (
            patch.object(MLBackend, 'update_state', return_value=None),
            patch.object(
                MLBackend,
                'get_versions',
                return_value=SimpleNamespace(status_code=200, response={'versions': ['v1']}),
            ),
            patch.object(S3ImportStorage, 'validate_connection', return_value=None),
            patch.object(S3ImportStorage, 'sync', return_value=None),
        ):
            for label, method, url, payload, expected in self._endpoints():
                with self.subTest(endpoint=label):
                    response = self._request(self.a_admin, method, url, payload)
                    self.assertEqual(
                        response.status_code,
                        expected,
                        f'{label}: A 组织管理员不应被误伤，实际 {response.status_code}: {response.content[:300]!r}',
                    )
